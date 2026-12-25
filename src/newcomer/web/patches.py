"""Hands out saved patches. The name of a file never comes from the browser."""

import errno
import hashlib
import os
import stat
from pathlib import Path

from pydantic import BaseModel

from newcomer.errors import UserError
from newcomer.investigate.repair import ACCEPTED
from newcomer.investigate.report import final_outcome
from newcomer.investigate.schemas import Investigation, Patch, RepairState
from newcomer.investigate.verify import patches_folder
from newcomer.redact import safe

MAX_BYTES = 5_000_000


class PatchView(BaseModel):
    candidate_id: str
    text: str
    """To read, not to apply: control codes are removed, and what looks like a secret is hidden."""
    altered: bool
    sha256: str
    downloadable: bool
    needs_acknowledgement: bool


def find_candidate(found: Investigation, candidate_id: str) -> tuple[RepairState, Patch] | None:
    for state in found.repairs:
        if state.candidate.id == candidate_id and state.patch:
            return state, state.patch
    return None


def read_patch(database: Path, investigation_id: str, candidate_id: str, patch: Patch) -> bytes:
    """The exact file that was verified, or an error. Never follows a link."""
    name = f"{investigation_id}-{candidate_id}.patch"
    if patch.file != name or "/" in name:
        raise UserError("The record names another file than this repair's patch.")
    try:
        descriptor = os.open(patches_folder(database) / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        gone = error.errno == errno.ENOENT
        raise UserError("The saved patch is gone." if gone else "The saved patch can't be opened.") from None
    with os.fdopen(descriptor, "rb") as file:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise UserError("The saved patch is not a file.")
        content = file.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise UserError("The saved patch is too large to show.")
    if hashlib.sha256(content).hexdigest() != patch.sha256:
        raise UserError("The saved patch was changed after it was made, so it is not handed out.")
    return content


def is_accepted(state: RepairState) -> bool:
    return bool(state.result and state.result.verdict in ACCEPTED)


def needs_acknowledgement(found: Investigation, state: RepairState, patch: Patch) -> bool:
    """Only a verified patch without anything suspicious can be taken without a warning. One that an older
    rule verified isn't enough: today it would be target_resolved."""
    verified = bool(state.result and state.result.verdict == "verified")
    return patch.seems_secret or not verified or bool(final_outcome(found).note)


def view_patch(found: Investigation, state: RepairState, patch: Patch, content: bytes) -> PatchView:
    exact = content.decode("utf-8", "replace")
    shown = str(safe(exact))
    return PatchView(
        candidate_id=state.candidate.id,
        text=shown,
        altered=shown != exact,
        sha256=patch.sha256,
        downloadable=is_accepted(state),
        needs_acknowledgement=needs_acknowledgement(found, state, patch),
    )
