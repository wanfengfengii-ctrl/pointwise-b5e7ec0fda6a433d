import json
import os
import sqlite3

from app.marks.store import list_committed_marks
from app.phase.errors import (
    PhaseBindingConflict,
    PhasePairConflict,
    PhaseSampleNotFound,
)
from app.phase.pairs import require_back_confirmation, require_pair
from app.phase.store import (
    fetch_sample,
    fetch_sample_for_pair,
    insert_sample,
    save_sample_evidence,
    save_signed_sample,
)
from app.phase.tokens import TokenInvalid, verify_evidence

EXTEND_FRONT = 'extend_front'
TRIM_BACK = 'trim_back'


def current_policy() -> str:
    policy = os.environ.get('PHASE_SAMPLE_POLICY', EXTEND_FRONT)
    return policy if policy in (EXTEND_FRONT, TRIM_BACK) else EXTEND_FRONT


def require_cut(value: object) -> tuple[int, int]:
    if not isinstance(value, list) or len(value) != 2:
        raise PhaseFieldInvalid('requested_cut must be two nonnegative integers')
    front_cut, back_cut = value
    if type(front_cut) is not int or type(back_cut) is not int:
        raise PhaseFieldInvalid('requested_cut must be two nonnegative integers')
    if front_cut < 0 or back_cut < 0:
        raise PhaseFieldInvalid('requested_cut values must be nonnegative')
    return front_cut, back_cut


class PhaseFieldInvalid(ValueError):
    pass


def _evidence_list(value: object) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item for item in value
    ):
        raise PhaseFieldInvalid('back_evidence must be an array of nonempty evidence strings')
    return list(value)


def _missing_sequences(available: set[int], cut: int) -> list[int]:
    return [sequence for sequence in range(1, cut + 1) if sequence not in available]


def _parse_back_evidence(pair, tokens) -> dict[int, dict]:
    receipts = {}
    for token in tokens:
        try:
            payload = verify_evidence(token)
        except TokenInvalid as error:
            raise PhaseBindingConflict(str(error)) from error
        receipt = payload.get('receipt')
        if (
            payload.get('pair_id') != pair.pair_id
            or payload.get('frame_id') != pair.back_frame_id
            or not isinstance(receipt, dict)
        ):
            raise PhaseBindingConflict('back evidence does not belong to this phase pair')
        sequence = receipt.get('actual_sequence')
        if type(sequence) is not int or sequence < 1:
            raise PhaseBindingConflict('back evidence receipt is not valid')
        receipts[sequence] = receipt
    return receipts


def _model_front_sequence(back_receipt: dict, front_index: dict[tuple[str, str], int]) -> int:
    model = back_receipt.get('model')
    if not isinstance(model, dict):
        raise PhaseBindingConflict('imitation receipt is missing its model origin')
    key = (model.get('frame_id'), model.get('request_id'))
    try:
        return front_index[key]
    except KeyError as error:
        raise PhaseBindingConflict('imitation model cannot be located on the front frame') from error


def _required_front_for_prefix(
    back_receipts: dict[int, dict], front_index: dict[tuple[str, str], int], length: int
) -> int | None:
    modeled = [
        sequence
        for sequence in range(1, length + 1)
        if 'model' in back_receipts[sequence]
    ]
    if not modeled:
        return None
    return max(
        _model_front_sequence(back_receipts[sequence], front_index)
        for sequence in modeled
    )


def _actual_cut(
    requested_cut: tuple[int, int],
    front_index: dict[tuple[str, str], int],
    back_receipts: dict[int, dict],
) -> tuple[int, int]:
    front_cut, back_cut = requested_cut
    needed_front = _required_front_for_prefix(back_receipts, front_index, back_cut)
    if needed_front is None or needed_front <= front_cut:
        return front_cut, back_cut
    if current_policy() == EXTEND_FRONT:
        return needed_front, back_cut
    longest = back_cut
    while longest > 0:
        prefix_need = _required_front_for_prefix(back_receipts, front_index, longest)
        if prefix_need is None or prefix_need <= front_cut:
            break
        longest -= 1
    return front_cut, longest


def _missing_body(record, front_sequences: set[int], back_sequences: set[int]) -> dict:
    missing = [
        {'side': 'front', 'sequence': sequence}
        for sequence in _missing_sequences(front_sequences, record.requested_cut[0])
    ]
    missing.extend(
        {'side': 'back', 'sequence': sequence}
        for sequence in _missing_sequences(back_sequences, record.requested_cut[1])
    )
    return {
        'pair_id': record.pair_id,
        'sample_id': record.sample_id,
        'requested_cut': list(record.requested_cut),
        'missing': missing,
    }


def get_phase_sample(db: sqlite3.Connection, sample_id: str) -> tuple[int, dict]:
    record = fetch_sample(db, sample_id)
    if record is None:
        raise PhaseSampleNotFound('phase sample is not known on this desk')
    if record.signed_json is not None:
        return 200, json.loads(record.signed_json)
    pair = require_pair(db, record.pair_id, 'front')
    front_marks = list_committed_marks(db, pair.front_frame_id)
    back_receipts = _parse_back_evidence(pair, record.evidence)
    return 202, _missing_body(
        record,
        {mark.actual_sequence for mark in front_marks},
        set(back_receipts),
    )


def post_phase_sample(
    db: sqlite3.Connection,
    pair_id: str,
    sample_id: str,
    requested_cut: tuple[int, int],
    back_confirmation: object,
    back_evidence: object,
) -> tuple[int, dict]:
    pair = require_pair(db, pair_id, 'front')
    require_back_confirmation(
        db,
        back_confirmation,
        pair.pair_id,
        pair.course_id,
        pair.front_frame_id,
        pair.back_frame_id,
    )
    new_evidence = _evidence_list(back_evidence)

    record = fetch_sample(db, sample_id)
    if record is None:
        existing = fetch_sample_for_pair(db, pair_id)
        if existing is not None:
            raise PhasePairConflict('this phase pair already has a phase sample')
        insert_sample(db, pair_id, sample_id, requested_cut)
        record = fetch_sample(db, sample_id)
    elif record.pair_id != pair_id:
        raise PhasePairConflict('sample_id is already used by another phase pair')
    elif record.requested_cut != requested_cut:
        raise PhasePairConflict('sample_id already fixes a different requested cut')

    with db:
        db.execute('BEGIN IMMEDIATE')
        merged = tuple(dict.fromkeys([*record.evidence, *new_evidence]))
        if merged != record.evidence:
            save_sample_evidence(db, sample_id, merged)
        record = fetch_sample(db, sample_id)

        if record.signed_json is not None:
            return 200, json.loads(record.signed_json)

        front_marks = list_committed_marks(db, pair.front_frame_id)
        back_receipts = _parse_back_evidence(pair, record.evidence)

        pending = _missing_body(
            record,
            {mark.actual_sequence for mark in front_marks},
            set(back_receipts),
        )
        if pending['missing']:
            return 202, pending

        back_prefix = {
            sequence: back_receipts[sequence]
            for sequence in range(1, requested_cut[1] + 1)
        }
        front_index = {
            (mark.receipt['frame_id'], mark.receipt['request_id']): mark.actual_sequence
            for mark in front_marks
        }
        front_cut, back_cut = _actual_cut(requested_cut, front_index, back_prefix)

        front_by_sequence = {mark.actual_sequence: mark for mark in front_marks}
        signed = {
            'pair_id': pair_id,
            'sample_id': sample_id,
            'requested_cut': list(requested_cut),
            'actual_cut': [front_cut, back_cut],
            'policy': current_policy(),
            'front_receipts': [
                front_by_sequence[sequence].receipt
                for sequence in range(1, front_cut + 1)
            ],
            'back_receipts': [
                back_prefix[sequence] for sequence in range(1, back_cut + 1)
            ],
        }
        save_signed_sample(db, sample_id, signed)
        return 200, signed
