from collections import deque
from dataclasses import dataclass
import time


@dataclass(frozen=True)
class TemporalDecision:
    """Outcome of evaluating one frame against the sliding-window temporal filter."""

    confirmed: bool
    streak: int
    suppressed_by_cooldown: bool
    window_size: int


class TemporalVerificationFilter:
    """Sliding-window FIFO filter requiring N consecutive positive frames with cooldown."""

    def __init__(self, window_size: int = 4, cooldown_seconds: float = 30.0) -> None:
        if window_size < 1:
            raise ValueError("window_size must be >= 1")
        if cooldown_seconds < 0:
            raise ValueError("cooldown_seconds must be >= 0")
        self.window_size = window_size
        self.cooldown_seconds = cooldown_seconds
        self._history: deque[bool] = deque(maxlen=window_size)
        self._streak: int = 0
        self._last_confirmed_at: float | None = None

    def update(self, has_detection: bool, now: float | None = None) -> TemporalDecision:
        """Record a frame detection flag and decide whether an alert should trigger."""
        current_time = time.monotonic() if now is None else now
        self._history.append(has_detection)
        self._streak = self._streak + 1 if has_detection else 0

        sustained = len(self._history) == self.window_size and all(self._history)
        if not sustained:
            return TemporalDecision(
                confirmed=False,
                streak=self._streak,
                suppressed_by_cooldown=False,
                window_size=self.window_size,
            )

        if (
            self._last_confirmed_at is not None
            and (current_time - self._last_confirmed_at) < self.cooldown_seconds
        ):
            return TemporalDecision(
                confirmed=False,
                streak=self._streak,
                suppressed_by_cooldown=True,
                window_size=self.window_size,
            )

        self._last_confirmed_at = current_time
        return TemporalDecision(
            confirmed=True,
            streak=self._streak,
            suppressed_by_cooldown=False,
            window_size=self.window_size,
        )

    def reset(self) -> None:
        """Reset sliding-window buffer, streak counter, and cooldown state."""
        self._history.clear()
        self._streak = 0
        self._last_confirmed_at = None
