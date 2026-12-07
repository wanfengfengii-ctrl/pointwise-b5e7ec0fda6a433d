import json
import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class PhasePair:
    pair_id: str
    course_id: str
    front_frame_id: str
    back_frame_id: str
    side: str
    confirmation: str


@dataclass(frozen=True)
class PhaseSampleRecord:
    pair_id: str
    sample_id: str
    requested_cut: tuple[int, int]
    evidence: tuple[str, ...]
    signed_json: str | None


def _add_column_if_missing(db: sqlite3.Connection, table: str, column: str, declaration: str) -> None:
    columns = {row['name'] for row in db.execute(f'PRAGMA table_info({table})')}
    if column not in columns:
        db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {declaration}')


def initialize_phase_store(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS phase_pairs (
            pair_id TEXT NOT NULL,
            course_id TEXT NOT NULL,
            front_frame_id TEXT NOT NULL,
            back_frame_id TEXT NOT NULL,
            side TEXT NOT NULL CHECK (side IN ('front', 'back')),
            local_frame_id TEXT NOT NULL UNIQUE,
            confirmation TEXT NOT NULL,
            PRIMARY KEY (pair_id, side)
        )
    ''')
    db.execute('''
        CREATE TABLE IF NOT EXISTS phase_samples (
            sample_id TEXT PRIMARY KEY,
            pair_id TEXT NOT NULL UNIQUE,
            requested_front INTEGER NOT NULL,
            requested_back INTEGER NOT NULL,
            evidence_json TEXT NOT NULL,
            signed_json TEXT
        )
    ''')
    _add_column_if_missing(db, 'marks', 'model_frame_id', 'TEXT')
    _add_column_if_missing(db, 'marks', 'model_request_id', 'TEXT')


def _pair(row: sqlite3.Row) -> PhasePair:
    return PhasePair(
        row['pair_id'],
        row['course_id'],
        row['front_frame_id'],
        row['back_frame_id'],
        row['side'],
        row['confirmation'],
    )


def fetch_pair(db: sqlite3.Connection, pair_id: str, side: str) -> PhasePair | None:
    row = db.execute(
        'SELECT * FROM phase_pairs WHERE pair_id = ? AND side = ?', (pair_id, side)
    ).fetchone()
    return None if row is None else _pair(row)


def find_pair_for_frame(db: sqlite3.Connection, frame_id: str) -> PhasePair | None:
    row = db.execute(
        'SELECT * FROM phase_pairs WHERE local_frame_id = ?', (frame_id,)
    ).fetchone()
    return None if row is None else _pair(row)


def insert_pair(db: sqlite3.Connection, pair: PhasePair) -> None:
    db.execute(
        '''INSERT INTO phase_pairs
           (pair_id, course_id, front_frame_id, back_frame_id, side, local_frame_id, confirmation)
           VALUES (?, ?, ?, ?, ?, ?, ?)''',
        (
            pair.pair_id,
            pair.course_id,
            pair.front_frame_id,
            pair.back_frame_id,
            pair.side,
            pair.front_frame_id if pair.side == 'front' else pair.back_frame_id,
            pair.confirmation,
        ),
    )


def fetch_sample(db: sqlite3.Connection, sample_id: str) -> PhaseSampleRecord | None:
    row = db.execute('SELECT * FROM phase_samples WHERE sample_id = ?', (sample_id,)).fetchone()
    if row is None:
        return None
    return PhaseSampleRecord(
        row['pair_id'],
        row['sample_id'],
        (row['requested_front'], row['requested_back']),
        tuple(json.loads(row['evidence_json'])),
        row['signed_json'],
    )


def fetch_sample_for_pair(db: sqlite3.Connection, pair_id: str) -> PhaseSampleRecord | None:
    row = db.execute(
        'SELECT * FROM phase_samples WHERE pair_id = ? ORDER BY rowid LIMIT 1', (pair_id,)
    ).fetchone()
    if row is None:
        return None
    return PhaseSampleRecord(
        row['pair_id'],
        row['sample_id'],
        (row['requested_front'], row['requested_back']),
        tuple(json.loads(row['evidence_json'])),
        row['signed_json'],
    )


def insert_sample(
    db: sqlite3.Connection, pair_id: str, sample_id: str, requested_cut: tuple[int, int]
) -> None:
    db.execute(
        '''INSERT INTO phase_samples
           (sample_id, pair_id, requested_front, requested_back, evidence_json, signed_json)
           VALUES (?, ?, ?, ?, ?, NULL)''',
        (sample_id, pair_id, requested_cut[0], requested_cut[1], '[]'),
    )


def save_sample_evidence(db: sqlite3.Connection, sample_id: str, evidence: tuple[str, ...]) -> None:
    db.execute(
        'UPDATE phase_samples SET evidence_json = ? WHERE sample_id = ?',
        (json.dumps(list(evidence)), sample_id),
    )


def save_signed_sample(db: sqlite3.Connection, sample_id: str, signed: dict) -> None:
    db.execute(
        'UPDATE phase_samples SET signed_json = ? WHERE sample_id = ?',
        (json.dumps(signed, separators=(',', ':')), sample_id),
    )
