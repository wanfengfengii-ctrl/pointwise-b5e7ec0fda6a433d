import sqlite3

from app.bench.intake import get_mount
from app.phase.errors import PhasePairConflict, PhasePairNotFound
from app.phase.store import PhasePair, fetch_pair, find_pair_for_frame, insert_pair
from app.phase.tokens import issue_confirmation, verify_confirmation
from app.templates.releases import get_release


def register_phase_pair(
    db: sqlite3.Connection,
    desk_id: str,
    pair_id: str,
    course_id: str,
    front_frame_id: str,
    back_frame_id: str,
) -> str:
    side = desk_id
    local_frame_id = front_frame_id if side == 'front' else back_frame_id
    with db:
        db.execute('BEGIN IMMEDIATE')
        mount = get_mount(db, local_frame_id)
        if mount.desk_id != desk_id:
            raise PhasePairConflict('frame belongs to a different desk')

        existing = fetch_pair(db, pair_id, side)
        if existing is not None:
            expected = (existing.course_id, existing.front_frame_id, existing.back_frame_id)
            if expected != (course_id, front_frame_id, back_frame_id):
                raise PhasePairConflict('pair_id already names a different phase pair')
            return existing.confirmation

        pattern = get_release(db, mount.release_id)
        if pattern.course_id != course_id:
            raise PhasePairConflict('frame does not belong to the reported course')

        bound = find_pair_for_frame(db, local_frame_id)
        if bound is not None:
            raise PhasePairConflict('frame is already registered to another phase pair')
        if _frame_has_marks(db, local_frame_id):
            raise PhasePairConflict('frame already carries committed marks')

        confirmation = issue_confirmation(
            side, pair_id, course_id, front_frame_id, back_frame_id
        )
        insert_pair(
            db,
            PhasePair(pair_id, course_id, front_frame_id, back_frame_id, side, confirmation),
        )
        return confirmation


def _frame_has_marks(db: sqlite3.Connection, frame_id: str) -> bool:
    row = db.execute('SELECT 1 FROM marks WHERE frame_id = ? LIMIT 1', (frame_id,)).fetchone()
    return row is not None


def require_pair(db: sqlite3.Connection, pair_id: str, side: str):
    pair = fetch_pair(db, pair_id, side)
    if pair is None:
        raise PhasePairNotFound('phase pair is not registered on this desk')
    return pair


def require_back_confirmation(
    db: sqlite3.Connection, token: object, pair_id: str, course_id: str,
    front_frame_id: str, back_frame_id: str,
) -> None:
    payload = verify_confirmation(token, 'back')
    if (
        payload.get('pair_id') != pair_id
        or payload.get('course_id') != course_id
        or payload.get('front_frame_id') != front_frame_id
        or payload.get('back_frame_id') != back_frame_id
    ):
        raise PhasePairConflict('back confirmation does not match this phase pair')
