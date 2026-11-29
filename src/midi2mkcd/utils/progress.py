"""
The ``progress(done, total)`` callback that long library work reports through
(the library never prints; the CLI turns it into a tqdm bar, other front ends
into whatever they show).
"""

from collections.abc import Callable

__all__ = ["ProgressCallback", "Steps"]

# progress(done, total), e.g. to drive a progress bar
ProgressCallback = Callable[[int, int], None]


class Steps:
    """
    Report a fixed number of steps to a progress callback: ``(0, total)`` when
    made, then ``(done, total)`` after each `advance`.
    """

    def __init__(self, total: int, progress: ProgressCallback | None) -> None:
        self.total = total
        self.done = 0
        self._progress = progress
        if progress is not None:
            progress(0, total)

    def advance(self) -> None:
        """Count one more step as done."""
        self.done += 1
        assert self.done <= self.total, f"step {self.done} of {self.total}"
        if self._progress is not None:
            self._progress(self.done, self.total)
