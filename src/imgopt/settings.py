from dataclasses import dataclass

FORMATS = ("avif", "webp", "jxl", "png", "jpg", "gif")   # conversion targets


@dataclass(frozen=True)
class Settings:
    lossy: bool = False
    quality: int = 80
    max_effort: bool = False
    keep_meta: bool = False
    best: tuple[str, ...] = ()      # formats to try; the smallest wins
    also: tuple[str, ...] = ()      # formats to always write
    replace: bool = False
    min_saving: float = 0.0         # percent
    dry_run: bool = False
    keep_dates: bool = False

    def enough(self, before: int, after: int) -> bool:
        """True if AFTER is smaller than BEFORE by at least min_saving percent."""
        return after < before and (before - after) * 100 >= self.min_saving * before
