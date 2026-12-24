"""Errors that can be included in the run report."""


class PrototypeError(Exception):
    """A failure that can be included in the verification report."""


class TemporaryAPIError(PrototypeError):
    """A temporary API failure that persisted after retries."""
