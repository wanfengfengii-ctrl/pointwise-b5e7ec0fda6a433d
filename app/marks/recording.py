import sqlite3

from app.bench.intake import get_mount
from app.marks.admission import require_own_desk, resolve_required_hole
from app.marks.progress import next_actual_sequence, read_progress
from app.marks.receipts import build_receipt, resolve_replay
from app.marks.store import ActualMark, fetch_mark_for_request, insert_mark
from app.phase.errors import ModelEvidenceConflict
from app.phase.store import find_pair_for_frame
from app.phase.tokens import TokenInvalid, verify_evidence
from app.templates.geometry import Cell
from app.templates.releases import get_release


class OccupiedHole(ValueError):
    pass


def _model_evidence(
    db: sqlite3.Connection, frame_id: str, canonical_cell: Cell, model_evidence: object
) -> tuple[str | None, str | None, dict | None]:
    if model_evidence is None:
        return None, None, None
    if not isinstance(model_evidence, str) or not model_evidence:
        raise ModelEvidenceConflict('model_evidence must be a nonempty evidence string')
    pair = find_pair_for_frame(db, frame_id)
    if pair is None or pair.side != 'back':
        raise ModelEvidenceConflict('frame is not registered as the back desk of a phase pair')
    try:
        payload = verify_evidence(model_evidence)
    except TokenInvalid as error:
        raise ModelEvidenceConflict(str(error)) from error
    receipt = payload.get('receipt')
    if (
        payload.get('pair_id') != pair.pair_id
        or payload.get('frame_id') != pair.front_frame_id
        or not isinstance(receipt, dict)
    ):
        raise ModelEvidenceConflict('evidence does not come from the paired front frame')
    try:
        modeled = Cell.from_pair(receipt.get('canonical_cell'))
        model_frame_id = receipt['frame_id']
        model_request_id = receipt['request_id']
    except (ValueError, KeyError, TypeError) as error:
        raise ModelEvidenceConflict('evidence receipt is not valid') from error
    if modeled != canonical_cell:
        raise ModelEvidenceConflict('model evidence is for a different canonical hole')
    if model_frame_id != pair.front_frame_id:
        raise ModelEvidenceConflict('evidence does not come from the paired front frame')
    return model_frame_id, model_request_id, receipt


def record_mark(
    db: sqlite3.Connection,
    frame_id: str,
    request_id: str,
    desk_id: str,
    desk_cell: object,
    model_evidence: object = None,
) -> dict:
    with db:
        db.execute('BEGIN IMMEDIATE')
        mount = get_mount(db, frame_id)
        require_own_desk(mount.desk_id, desk_id)
        previous = fetch_mark_for_request(db, frame_id, request_id)
        if previous is not None:
            if (model_evidence is None) != (previous.model_frame_id is None):
                raise ModelEvidenceConflict(
                    'request_id already names a mark with different evidence'
                )
            receipt = resolve_replay(previous, desk_id, desk_cell)
            if previous.model_frame_id is not None:
                model_frame_id, model_request_id, _ = _model_evidence(
                    db, frame_id, previous.canonical_cell, model_evidence
                )
                if (model_frame_id, model_request_id) != (
                    previous.model_frame_id,
                    previous.model_request_id,
                ):
                    raise ModelEvidenceConflict('request_id already names a different model')
            return receipt

        pattern = get_release(db, mount.release_id)
        local, canonical = resolve_required_hole(mount, pattern, desk_cell)
        model_frame_id, model_request_id, _ = _model_evidence(
            db, frame_id, canonical, model_evidence
        )
        progress = read_progress(db, frame_id)
        if canonical in progress.occupied:
            raise OccupiedHole('this physical hole already has a successful mark')
        sequence = next_actual_sequence(progress)
        receipt = build_receipt(mount, request_id, local, canonical, sequence)
        if model_frame_id is not None:
            receipt['model'] = {'frame_id': model_frame_id, 'request_id': model_request_id}
        insert_mark(
            db,
            ActualMark(
                frame_id, request_id, desk_id, local, canonical, sequence, receipt,
                model_frame_id, model_request_id,
            ),
        )
        return receipt
