import sqlite3

from app.bench.intake import get_mount
from app.marks.store import fetch_mark_for_request
from app.phase.errors import PhaseEvidenceUnavailable
from app.phase.store import find_pair_for_frame
from app.phase.tokens import issue_evidence
from app.templates.releases import get_release


def issue_phase_evidence(
    db: sqlite3.Connection, frame_id: str, request_id: str
) -> str:
    pair = find_pair_for_frame(db, frame_id)
    if pair is None:
        raise PhaseEvidenceUnavailable('frame is not registered in a phase pair')
    mark = fetch_mark_for_request(db, frame_id, request_id)
    if mark is None:
        raise PhaseEvidenceUnavailable('no successful mark for this frame and request')
    mount = get_mount(db, frame_id)
    pattern = get_release(db, mount.release_id)
    other_frame_id = pair.back_frame_id if pair.side == 'front' else pair.front_frame_id
    return issue_evidence(
        pair.pair_id, pattern.course_id, frame_id, other_frame_id, mark.receipt
    )
