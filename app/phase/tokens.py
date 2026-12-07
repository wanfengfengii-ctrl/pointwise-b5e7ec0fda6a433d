import base64
import hashlib
import hmac
import json
import os


class TokenInvalid(ValueError):
    pass


CONFIRMATION_KIND = 'phase_confirmation'
EVIDENCE_KIND = 'phase_evidence'


def _key() -> bytes:
    shared = os.environ.get('PHASE_SHARED_KEY')
    if shared:
        return shared.encode('utf-8')
    return hashlib.sha256(b'phase-local-' + str(os.getpid()).encode('utf-8')).digest()


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')


def _b64decode(value: str) -> bytes:
    padding = '=' * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def issue_token(payload: dict) -> str:
    body = _b64encode(json.dumps(payload, separators=(',', ':'), sort_keys=True).encode('utf-8'))
    signature = hmac.new(_key(), body.encode('ascii'), hashlib.sha256).digest()
    return body + '.' + _b64encode(signature)


def verify_token(token: object, expected_kind: str) -> dict:
    if not isinstance(token, str) or not token or token.count('.') != 1:
        raise TokenInvalid('phase token must be a nonempty signed string')
    body, signature = token.split('.')
    try:
        expected = hmac.new(_key(), body.encode('ascii'), hashlib.sha256).digest()
        if not hmac.compare_digest(_b64decode(signature), expected):
            raise TokenInvalid('phase token signature does not match')
        payload = json.loads(_b64decode(body).decode('utf-8'))
    except (ValueError, UnicodeError, json.JSONDecodeError) as error:
        raise TokenInvalid('phase token is not valid') from error
    if not isinstance(payload, dict) or payload.get('kind') != expected_kind:
        raise TokenInvalid('phase token kind does not match')
    return payload


def confirmation_payload(
    side: str, pair_id: str, course_id: str, front_frame_id: str, back_frame_id: str
) -> dict:
    return {
        'kind': CONFIRMATION_KIND,
        'side': side,
        'pair_id': pair_id,
        'course_id': course_id,
        'front_frame_id': front_frame_id,
        'back_frame_id': back_frame_id,
    }


def issue_confirmation(
    side: str, pair_id: str, course_id: str, front_frame_id: str, back_frame_id: str
) -> str:
    return issue_token(confirmation_payload(side, pair_id, course_id, front_frame_id, back_frame_id))


def verify_confirmation(token: object, side: str) -> dict:
    payload = verify_token(token, CONFIRMATION_KIND)
    if payload.get('side') != side:
        raise TokenInvalid('confirmation was issued for the other desk side')
    return payload


def issue_evidence(pair_id: str, course_id: str, frame_id: str, other_frame_id: str, receipt: dict) -> str:
    return issue_token({
        'kind': EVIDENCE_KIND,
        'pair_id': pair_id,
        'course_id': course_id,
        'frame_id': frame_id,
        'other_frame_id': other_frame_id,
        'receipt': receipt,
    })


def verify_evidence(token: object) -> dict:
    return verify_token(token, EVIDENCE_KIND)
