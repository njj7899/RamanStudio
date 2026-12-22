"""Application execution-mode and data-path resolution.

All writable locations are derived from one declarative layout. Consumers use
named properties for common paths or generic mapping helpers for future path
roles.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Iterable, Mapping

RAMAN_DATA_HOME_ENV = "RAMAN_DATA_HOME"
LOCAL_APP_DATA_ENV = "LOCALAPPDATA"
PORTABLE_MARKER_FILE = "portable.mode"
INSTALLED_DATA_RELATIVE_PATH = ("RamanStudio",)


class AppPathError(RuntimeError):
    """Raised when a safe application-data location cannot be resolved or used."""


class ExecutionMode(str, Enum):
    """How the application code is currently being executed."""

    SOURCE = "source"
    PORTABLE = "portable"
    INSTALLED = "installed"


class DataHomeSource(str, Enum):
    """Why the current writable application-data root was selected."""

    EXPLICIT = "explicit"
    ENVIRONMENT = "environment"
    MODE_DEFAULT = "mode_default"


class PathKind(str, Enum):
    DIRECTORY = "directory"
    FILE = "file"


@dataclass(frozen=True, slots=True)
class PathSpec:
    """One path role relative to the writable application-data root."""

    name: str
    relative_parts: tuple[str, ...]
    kind: PathKind
    create: bool = False


PATH_LAYOUT: tuple[PathSpec, ...] = (
    PathSpec("runtime_root", ("runtime",), PathKind.DIRECTORY, create=True),
    PathSpec(
        "workspace_root",
        ("runtime", "workspaces"),
        PathKind.DIRECTORY,
        create=True,
    ),
    PathSpec(
        "preferences_root",
        ("runtime", "preferences"),
        PathKind.DIRECTORY,
        create=True,
    ),
    PathSpec(
        "preferences_file",
        ("runtime", "preferences", "user_defaults.tmp"),
        PathKind.FILE,
    ),
    PathSpec("logs_root", ("logs",), PathKind.DIRECTORY, create=True),
    PathSpec("backups_root", ("backups",), PathKind.DIRECTORY, create=True),
    PathSpec("migrations_root", ("migrations",), PathKind.DIRECTORY, create=True),
    PathSpec("state_root", ("state",), PathKind.DIRECTORY, create=True),
)
_PATH_SPEC_BY_NAME = MappingProxyType({spec.name: spec for spec in PATH_LAYOUT})


@dataclass(frozen=True, slots=True)
class AppPaths:
    """Resolved absolute paths and their execution context."""

    mode: ExecutionMode
    data_home_source: DataHomeSource
    is_frozen: bool
    bundle_root: Path
    project_root: Path
    application_root: Path
    app_data_root: Path
    _locations: Mapping[str, Path]

    def get(self, name: str) -> Path:
        """Return one layout path by role name."""

        try:
            return self._locations[name]
        except KeyError as exc:
            raise KeyError(f"Unknown application path role: {name}") from exc

    def as_mapping(self, *, include_roots: bool = True) -> dict[str, Path]:
        """Return a copy suitable for future diagnostics or support packages."""

        result = dict(self._locations)
        if include_roots:
            result = {
                "bundle_root": self.bundle_root,
                "project_root": self.project_root,
                "application_root": self.application_root,
                "app_data_root": self.app_data_root,
                **result,
            }
        return result

    def iter_directories(self, *, create_only: bool = False) -> Iterable[Path]:
        """Iterate directory roles in declarative layout order."""

        for spec in PATH_LAYOUT:
            if spec.kind is not PathKind.DIRECTORY:
                continue
            if create_only and not spec.create:
                continue
            yield self.get(spec.name)

    @property
    def runtime_root(self) -> Path:
        return self.get("runtime_root")

    @property
    def workspace_root(self) -> Path:
        return self.get("workspace_root")

    @property
    def preferences_root(self) -> Path:
        return self.get("preferences_root")

    @property
    def preferences_file(self) -> Path:
        return self.get("preferences_file")

    @property
    def logs_root(self) -> Path:
        return self.get("logs_root")

    @property
    def backups_root(self) -> Path:
        return self.get("backups_root")

    @property
    def migrations_root(self) -> Path:
        return self.get("migrations_root")

    @property
    def state_root(self) -> Path:
        return self.get("state_root")


def _absolute_path(path: str | Path) -> Path:
    """Return an expanded absolute path without requiring it to exist."""

    return Path(path).expanduser().resolve()


def _source_project_root() -> Path:
    """Locate the repository root from this module instead of the process CWD."""

    return Path(__file__).resolve().parents[1]


def _resolve_default_bundle_root(*, project: Path, frozen: bool) -> Path:
    """Locate read-only bundled resources for source and PyInstaller builds."""

    if frozen:
        pyinstaller_root = getattr(sys, "_MEIPASS", None)
        if pyinstaller_root:
            return _absolute_path(pyinstaller_root)
    return project


def _environment_value(
    environ: Mapping[str, str],
    name: str,
    *,
    required: bool = False,
) -> str | None:
    if name not in environ:
        if required:
            raise AppPathError(
                f"無法取得 Windows 使用者資料目錄 {name}。"
                f"請確認 Windows 使用者環境設定，或設定 {RAMAN_DATA_HOME_ENV}。"
            )
        return None

    value = str(environ[name]).strip()
    if not value:
        if name == RAMAN_DATA_HOME_ENV:
            raise AppPathError(
                f"{RAMAN_DATA_HOME_ENV} 已設定但內容為空白，"
                "請移除該環境變數或指定有效的資料根目錄。"
            )
        raise AppPathError(
            f"Windows 使用者資料目錄 {name} 為空白。"
            f"請確認 Windows 使用者環境設定，或設定 {RAMAN_DATA_HOME_ENV}。"
        )
    return value


def _coerce_mode(value: ExecutionMode | str) -> ExecutionMode:
    try:
        return value if isinstance(value, ExecutionMode) else ExecutionMode(value)
    except ValueError as exc:
        raise AppPathError(f"不支援的執行模式：{value}") from exc


def _resolve_mode(
    *,
    explicit_mode: ExecutionMode | str | None,
    application: Path,
    frozen: bool,
) -> ExecutionMode:
    if explicit_mode is not None:
        return _coerce_mode(explicit_mode)
    if (application / PORTABLE_MARKER_FILE).is_file():
        return ExecutionMode.PORTABLE
    if frozen:
        return ExecutionMode.INSTALLED
    return ExecutionMode.SOURCE


def _resolve_default_application_root(*, project: Path, frozen: bool) -> Path:
    if frozen:
        return Path(sys.executable).resolve().parent
    return project


def _resolve_app_data_root(
    *,
    explicit_root: str | Path | None,
    environ: Mapping[str, str],
    mode: ExecutionMode,
    project: Path,
    application: Path,
) -> tuple[Path, DataHomeSource]:
    if explicit_root is not None:
        return _absolute_path(explicit_root), DataHomeSource.EXPLICIT

    environment_override = _environment_value(environ, RAMAN_DATA_HOME_ENV)
    if environment_override is not None:
        return _absolute_path(environment_override), DataHomeSource.ENVIRONMENT

    if mode is ExecutionMode.PORTABLE:
        return application, DataHomeSource.MODE_DEFAULT
    if mode is ExecutionMode.INSTALLED:
        local_app_data = _environment_value(
            environ,
            LOCAL_APP_DATA_ENV,
            required=True,
        )
        assert local_app_data is not None
        return (
            _absolute_path(local_app_data).joinpath(*INSTALLED_DATA_RELATIVE_PATH),
            DataHomeSource.MODE_DEFAULT,
        )
    return project, DataHomeSource.MODE_DEFAULT


def _build_locations(app_data: Path) -> Mapping[str, Path]:
    return MappingProxyType(
        {
            spec.name: app_data.joinpath(*spec.relative_parts)
            for spec in PATH_LAYOUT
        }
    )


def resolve_app_paths(
    *,
    project_root_path: str | Path | None = None,
    bundle_root_path: str | Path | None = None,
    application_root_path: str | Path | None = None,
    app_data_root_path: str | Path | None = None,
    execution_mode: ExecutionMode | str | None = None,
    environ: Mapping[str, str] | None = None,
    is_frozen: bool | None = None,
) -> AppPaths:
    """Resolve execution mode and all writable application paths.

    Data-root precedence is explicit argument, ``RAMAN_DATA_HOME``, portable
    marker, installed/frozen default, then source default. Bundled resources are
    resolved independently from both the executable directory and writable data.
    """

    environment = os.environ if environ is None else environ
    frozen = bool(getattr(sys, "frozen", False)) if is_frozen is None else is_frozen
    project = (
        _absolute_path(project_root_path)
        if project_root_path is not None
        else _source_project_root()
    )
    bundle = (
        _absolute_path(bundle_root_path)
        if bundle_root_path is not None
        else _resolve_default_bundle_root(project=project, frozen=frozen)
    )
    application = (
        _absolute_path(application_root_path)
        if application_root_path is not None
        else _resolve_default_application_root(project=project, frozen=frozen)
    )
    mode = _resolve_mode(
        explicit_mode=execution_mode,
        application=application,
        frozen=frozen,
    )
    app_data, data_source = _resolve_app_data_root(
        explicit_root=app_data_root_path,
        environ=environment,
        mode=mode,
        project=project,
        application=application,
    )

    return AppPaths(
        mode=mode,
        data_home_source=data_source,
        is_frozen=frozen,
        bundle_root=bundle,
        project_root=project,
        application_root=application,
        app_data_root=app_data,
        _locations=_build_locations(app_data),
    )


def ensure_app_directories(paths: AppPaths | None = None) -> AppPaths:
    """Create writable application-data directories without touching files."""

    resolved = paths or resolve_app_paths()
    for directory in resolved.iter_directories(create_only=True):
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise AppPathError(f"無法建立 Raman Data Tool 資料目錄：{directory}") from exc
    return resolved


def bundle_root() -> Path:
    return resolve_app_paths().bundle_root


def project_root() -> Path:
    return resolve_app_paths().project_root


def application_root() -> Path:
    return resolve_app_paths().application_root


def app_data_root() -> Path:
    return resolve_app_paths().app_data_root


def runtime_root() -> Path:
    return resolve_app_paths().runtime_root


def workspace_root() -> Path:
    return resolve_app_paths().workspace_root


def preferences_root() -> Path:
    return resolve_app_paths().preferences_root


def preferences_file() -> Path:
    return resolve_app_paths().preferences_file


def logs_root() -> Path:
    return resolve_app_paths().logs_root


def backups_root() -> Path:
    return resolve_app_paths().backups_root


def migrations_root() -> Path:
    return resolve_app_paths().migrations_root


def state_root() -> Path:
    return resolve_app_paths().state_root
