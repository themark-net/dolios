"""Keep model-choice tests off the real ~/.config/dolios and ~/.local/state/dolios.

Call begin() in setUp and end() in tearDown. Subprocesses should use
subprocess_env() so XDG_CONFIG_HOME and XDG_STATE_HOME are the temp dirs too.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

# Names that can change resolve() or the compare ledger. Cleared, then the
# four paths below are pointed at the temp dir.
ISOLATED_KEYS = (
    "HOME",
    "TMPDIR",
    "DOLIOS_MODEL_CATALOG_FIT",
    "DOLIOS_MODEL_EVAL_LANE",
    "DOLIOS_MODEL_EVAL_SUITE",
    "DOLIOS_MODEL_MATRIX",
    "DOLIOS_MODEL_DECISION_ROUTE",
    "DOLIOS_MODEL_BUILD_LANE",
    "DOLIOS_CATFIT_MODEL",
    "EVAL_MODEL",
    "EVAL_GATE_MODEL",
    "EVAL_MODE",
    "EVAL_MODELS",
    "LITELLM_SMOKE_MODEL",
    "DOLIOS_LOCAL_BUILD_MODEL",
    "DOLIOS_JEV_MODEL",
    "DOLIOS_MODEL_CHOICE_PATH",
    "DOLIOS_COMPARE_STATE_PATH",
    "DOLIOS_COMPARE_REMIND_DAYS",
    "DOLIOS_MODEL_NO_PAID",
    "DOLIOS_PRICE_REFRESH_STATE",
    "DOLIOS_ROOT",
    "DOLIOS_VENV",
    "TIKTOKEN_CACHE_DIR",
    "XDG_CONFIG_HOME",
    "XDG_STATE_HOME",
)


def _mkdtemp_outside_repo(prefix: str) -> Path:
    """User model-choice config must not land inside the repo.

    tests/test_mvp_1031_receipt.py sets tempfile.tempdir to <repo>/tmp at
    import. A plain mkdtemp would then fail the outside-the-repo checks.
    """
    repo = Path(__file__).resolve().parents[1].resolve()
    candidate = Path(tempfile.gettempdir()).resolve()
    if candidate == repo or repo in candidate.parents:
        return Path(tempfile.mkdtemp(prefix=prefix, dir="/tmp"))
    return Path(tempfile.mkdtemp(prefix=prefix))


def begin(prefix: str = "dolios-mc-iso-") -> tuple[Path, dict]:
    tmp = _mkdtemp_outside_repo(prefix)
    saved = {key: os.environ.get(key) for key in ISOLATED_KEYS}
    saved["_tempfile_tempdir"] = tempfile.tempdir
    for key in ISOLATED_KEYS:
        os.environ.pop(key, None)
    home = tmp / "home"
    home.mkdir()
    os.environ["HOME"] = str(home)
    os.environ["TMPDIR"] = str(tmp)
    tempfile.tempdir = str(tmp)
    os.environ["DOLIOS_MODEL_NO_PAID"] = "1"
    os.environ["DOLIOS_MODEL_CHOICE_PATH"] = str(tmp / "model-choice.json")
    os.environ["DOLIOS_COMPARE_STATE_PATH"] = str(tmp / "model-compare.json")
    os.environ["XDG_CONFIG_HOME"] = str(tmp / "xdg-config")
    os.environ["XDG_STATE_HOME"] = str(tmp / "xdg-state")
    (tmp / "xdg-config").mkdir()
    (tmp / "xdg-state").mkdir()
    return tmp, saved


def end(tmp: Path, saved: dict) -> None:
    tempfile.tempdir = saved.pop("_tempfile_tempdir", tempfile.tempdir)
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    shutil.rmtree(tmp, ignore_errors=True)


def isolate_env(env: dict, root: Path) -> dict:
    """Point a child env at temp model-choice paths and drop task overrides."""
    root = Path(root)
    for key in ISOLATED_KEYS:
        if key in (
            "DOLIOS_MODEL_NO_PAID",
            "DOLIOS_MODEL_CHOICE_PATH",
            "DOLIOS_COMPARE_STATE_PATH",
            "XDG_CONFIG_HOME",
            "XDG_STATE_HOME",
        ):
            continue
        env.pop(key, None)
    env["DOLIOS_MODEL_NO_PAID"] = "1"
    env["DOLIOS_MODEL_CHOICE_PATH"] = str(root / "model-choice.json")
    env["DOLIOS_COMPARE_STATE_PATH"] = str(root / "model-compare.json")
    env["XDG_CONFIG_HOME"] = str(root / "xdg-config")
    env["XDG_STATE_HOME"] = str(root / "xdg-state")
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    env["HOME"] = str(home)
    env["TMPDIR"] = str(root)
    Path(env["XDG_CONFIG_HOME"]).mkdir(parents=True, exist_ok=True)
    Path(env["XDG_STATE_HOME"]).mkdir(parents=True, exist_ok=True)
    return env


def subprocess_env(base: dict | None = None, root: Path | None = None) -> dict:
    """Child env with the isolated paths. Creates the dirs when missing."""
    env = dict(os.environ if base is None else base)
    if root is None:
        choice = env.get("DOLIOS_MODEL_CHOICE_PATH") or ""
        root = Path(choice).parent if choice else Path(tempfile.mkdtemp(prefix="dolios-mc-sub-"))
    root = Path(root)
    config = root / "xdg-config"
    state = root / "xdg-state"
    config.mkdir(parents=True, exist_ok=True)
    state.mkdir(parents=True, exist_ok=True)
    env["DOLIOS_MODEL_NO_PAID"] = "1"
    env["DOLIOS_MODEL_CHOICE_PATH"] = env.get("DOLIOS_MODEL_CHOICE_PATH") or str(root / "model-choice.json")
    env["DOLIOS_COMPARE_STATE_PATH"] = env.get("DOLIOS_COMPARE_STATE_PATH") or str(root / "model-compare.json")
    env["XDG_CONFIG_HOME"] = env.get("XDG_CONFIG_HOME") or str(config)
    env["XDG_STATE_HOME"] = env.get("XDG_STATE_HOME") or str(state)
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    env["HOME"] = env.get("HOME") or str(home)
    env["TMPDIR"] = env.get("TMPDIR") or str(root)
    return env
