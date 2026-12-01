import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Settings:
    code_dir: Path
    worktrees_dir: Path

    @classmethod
    def from_env(cls) -> "Settings":
        code_dir = Path(os.environ.get("WT_CODE_DIR", "~/code")).expanduser().resolve()
        worktrees = Path(
            os.environ.get("WT_WORKTREES_DIR", str(code_dir / "worktrees"))
        )
        return cls(code_dir, worktrees.expanduser().resolve())
