from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

import yaml

from .backup import CONFIG_BACKUP_IGNORED_SYMLINKS
from .models import (
    AddonSpec,
    AddonsSpec,
    BackupSpec,
    EnsureLineSpec,
    ExtraModuleSpec,
    FirmwareSpec,
    InstallSpec,
    LineSpec,
    ManagedTreeSpec,
    Manifest,
    PACKAGE_BOARDS,
    PackageBoards,
    PackageMeta,
    PatchSetSpec,
    PatchSpec,
    PatchVariantSpec,
    SectionPatchSpec,
    SectionPatchVariantSpec,
    PostflightSpec,
    PreflightSpec,
    PrinterSpec,
    RestoreSet,
    SectionSpec,
    SourcePatchSpec,
    SourcePatchVariantSpec,
    StateSpec,
    SystemAptSourcesSpec,
    SystemDnsSpec,
    SystemFluiddBuildSpec,
    SystemValveOilUiSpec,
    SystemFluiddBundleSpec,
    SystemFluiddFilamentConfigSpec,
    SystemOptionalServiceSpec,
    SystemOptimizationsSpec,
    SystemQidiClientStaticGifsSpec,
    SystemMoonrakerMetadata3mfSpec,
    SystemMoonrakerSpeedupsSpec,
    SystemRockchipRootSyncSpec,
    SystemServicesSpec,
    SystemWheelSpec,
    SystemKernelModuleSpec,
    SystemKlipperTreeSpec,
    SystemZramSwapSpec,
    TargetFirmwareSpec,
    ImagePin,
)


class ManifestValidationError(ValueError):
    pass


def load_manifest(path: Path) -> Manifest:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ManifestValidationError(f"Could not read manifest: {path}") from exc
    try:
        return _parse_manifest_text(text)
    except yaml.YAMLError as exc:
        raise ManifestValidationError(f"Could not parse manifest: {path}") from exc


# The parsed manifest is immutable, so one parse serves every load of the same text.
@lru_cache(maxsize=4)
def _parse_manifest_text(text: str) -> Manifest:
    return parse_manifest(yaml.safe_load(text))


def parse_manifest(raw: Any) -> Manifest:
    if not isinstance(raw, dict):
        raise ManifestValidationError("Manifest root must be a mapping.")
    schema_version = _require_int(raw, "schema_version")
    if schema_version != 1:
        raise ManifestValidationError("Manifest schema_version must be 1.")

    package_raw = _require_mapping(raw, "package")
    package = PackageMeta(
        id=_require_str(package_raw, "id"),
        display_name=_require_str(package_raw, "display_name"),
        version=_require_str(package_raw, "version"),
    )

    printers = _parse_printers(raw)
    firmware = FirmwareSpec(
        supported=tuple(version for printer in printers for version in printer.firmware)
    )

    backup_raw = _require_mapping(raw, "backup")
    backup = BackupSpec(
        source_directory=_validate_relative_path(
            _require_str(backup_raw, "source_directory"), allowed_roots=("config",)
        ),
        label_prefix=_require_str(backup_raw, "label_prefix"),
    )

    state_raw = _require_mapping(raw, "state")
    state = StateSpec(
        record_file=_validate_relative_path(
            _require_str(state_raw, "record_file"), allowed_roots=("config",)
        )
    )

    preflight = _parse_preflight(_require_mapping(raw, "preflight"))

    install_raw = _require_mapping(raw, "install")
    if "managed_trees" in install_raw:
        raise ManifestValidationError(
            "install.managed_trees is not supported; use install.managed_tree."
        )
    if "managed_files" in install_raw:
        raise ManifestValidationError("install.managed_files is not supported.")
    managed_tree_raw = _require_mapping(install_raw, "managed_tree")
    ensure_lines = tuple(
        EnsureLineSpec(
            id=_require_str(item, "id"),
            file=_validate_relative_path(
                _require_str(item, "file"), allowed_roots=("config",)
            ),
            line=_require_str(item, "line"),
            after=_require_str(item, "after"),
        )
        for item in _require_list_of_mapping(install_raw, "ensure_lines")
    )
    if len(ensure_lines) != 1:
        raise ManifestValidationError(
            "Manifest must define exactly one install.ensure_lines entry."
        )
    source_patches = _parse_source_patches(install_raw, firmware)
    extra_modules = _parse_extra_modules(install_raw)
    # A Klipper restart marker names both kinds by id and destination.
    if {patch.id for patch in source_patches} & {module.id for module in extra_modules} or (
        {patch.destination for patch in source_patches} & {module.destination for module in extra_modules}
    ):
        raise ManifestValidationError(
            "install.source_patches and install.extra_modules must not share an id or destination."
        )
    install = InstallSpec(
        ensure_directories=tuple(
            _validate_relative_path(item, allowed_roots=("config",))
            for item in _require_list_of_str(install_raw, "ensure_directories")
        ),
        managed_tree=ManagedTreeSpec(
            id=_require_str(managed_tree_raw, "id"),
            source=_validate_relative_path(
                _require_str(managed_tree_raw, "source"), allowed_roots=("klipper",)
            ),
            destination=_validate_relative_path(
                _require_str(managed_tree_raw, "destination"), allowed_roots=("config",)
            ),
            mode=_validate_managed_tree_mode(_require_str(managed_tree_raw, "mode")),
            required_files=tuple(
                _validate_tree_relative_path(item)
                for item in _optional_list_of_str(managed_tree_raw, "required_files")
            ),
        ),
        ensure_lines=ensure_lines,
        source_patches=source_patches,
        extra_modules=extra_modules,
    )

    patches = _parse_patches(_require_mapping(raw, "patches"), firmware.supported)

    postflight_raw = _require_mapping(raw, "postflight")
    if "verify_files" in postflight_raw:
        raise ManifestValidationError(
            "postflight.verify_files is not supported; install.managed_tree defines "
            "postflight file verification."
        )
    postflight = PostflightSpec(
        verify_lines=tuple(
            LineSpec(
                file=_validate_relative_path(
                    _require_str(item, "file"), allowed_roots=("config",)
                ),
                line=_require_str(item, "line"),
            )
            for item in _require_list_of_mapping(postflight_raw, "verify_lines")
        ),
    )

    system_optimizations = _parse_system_optimizations(raw)
    if system_optimizations is not None:
        listed = set(firmware.supported)
        for key, _ in system_optimizations.klipper_tree.qidi_modules:
            if key not in listed:
                raise ManifestValidationError(f"system_optimizations.klipper_tree.qidi_modules.{key} is not a listed firmware.")
    return Manifest(
        schema_version=schema_version,
        package=package,
        printers=printers,
        firmware=firmware,
        backup=backup,
        state=state,
        preflight=preflight,
        install=install,
        patches=patches,
        postflight=postflight,
        system_optimizations=system_optimizations,
        addons=_parse_addons(raw, zram_swap=system_optimizations.zram_swap if system_optimizations else None),
    )


# Releases may ship without being tested on community printers (PrinterSpec.support).
PRINTER_SUPPORT_LEVELS = ("official", "community")


def _parse_patches(raw: dict[str, Any], supported_firmwares: tuple[str, ...]) -> PatchSetSpec:
    patch_specs: list[PatchSpec] = []
    seen_patch_ids: set[str] = set()
    seen_targets: set[tuple[str, str, str]] = set()
    for item in _require_list_of_mapping(raw, "set_options"):
        patch_id = _require_str(item, "id")
        if patch_id in seen_patch_ids:
            raise ManifestValidationError(f"Duplicate patch id: {patch_id}")
        seen_patch_ids.add(patch_id)
        patch = PatchSpec(
            id=patch_id,
            file=_validate_relative_path(
                _require_str(item, "file"), allowed_roots=("config",)
            ),
            section=_require_str(item, "section"),
            option=_require_str(item, "option"),
            variants=tuple(
                PatchVariantSpec(
                    firmwares=_require_unique_str_list(variant, "firmwares", non_empty=True),
                    expected=_require_str(variant, "expected"),
                    desired=_require_str(variant, "desired"),
                    maximum=_optional_maximum(variant, patch_id),
                )
                for variant in _require_list_of_mapping(item, "variants")
            ),
            maximum=_optional_maximum(item, patch_id),
        )
        _validate_patch_maximum(patch)
        if patch.target_tuple in seen_targets:
            raise ManifestValidationError(
                "Duplicate patch target: " + " / ".join(patch.target_tuple)
            )
        seen_targets.add(patch.target_tuple)
        _validate_patch_variant_coverage(patch, supported_firmwares)
        patch_specs.append(patch)

    section_patch_specs: list[SectionPatchSpec] = []
    for item in _require_list_of_mapping(raw, "delete_sections"):
        patch_id = _require_str(item, "id")
        if patch_id in seen_patch_ids:
            raise ManifestValidationError(f"Duplicate patch id: {patch_id}")
        seen_patch_ids.add(patch_id)
        patch = SectionPatchSpec(
            id=patch_id,
            file=_validate_relative_path(
                _require_str(item, "file"), allowed_roots=("config",)
            ),
            section=_require_str(item, "section"),
            variants=tuple(
                SectionPatchVariantSpec(
                    firmwares=_require_unique_str_list(variant, "firmwares", non_empty=True),
                    expected_normalized_sha256=_require_sha256(
                        variant, "expected_normalized_sha256"
                    ),
                )
                for variant in _require_list_of_mapping(item, "variants")
            ),
        )
        if patch.target_tuple in seen_targets:
            raise ManifestValidationError(
                "Duplicate patch target: " + " / ".join(patch.target_tuple)
            )
        seen_targets.add(patch.target_tuple)
        _validate_patch_variant_coverage(patch, supported_firmwares)
        section_patch_specs.append(patch)
    return PatchSetSpec(
        set_options=tuple(patch_specs), delete_sections=tuple(section_patch_specs)
    )



def _parse_preflight(raw: dict[str, Any]) -> PreflightSpec:
    return PreflightSpec(
        required_files=tuple(
            _validate_relative_path(item, allowed_roots=("config",))
            for item in _require_list_of_str(raw, "required_files")
        ),
        required_sections=tuple(
            SectionSpec(
                file=_validate_relative_path(
                    _require_str(item, "file"), allowed_roots=("config",)
                ),
                section=_require_str(item, "section"),
            )
            for item in _require_list_of_mapping(raw, "required_sections")
        ),
        required_lines=tuple(
            LineSpec(
                file=_validate_relative_path(
                    _require_str(item, "file"), allowed_roots=("config",)
                ),
                line=_require_str(item, "line"),
            )
            for item in _require_list_of_mapping(raw, "required_lines")
        ),
    )



# Firmware keys identify the printer, so no key may belong to two printers. A printer whose SOC versions repeat
# another printer's gives its keys a firmware_key_prefix. The firmware manifest's SOC file name (QD_MAX4_SOC_...,
# QD_PLUS5_SOC_..., S5_SOC_...) picks between printers that share a version at runtime.
def _parse_printers(raw: dict[str, Any]) -> tuple[PrinterSpec, ...]:
    printers: list[PrinterSpec] = []
    ids: set[str] = set()
    prefixes: set[str] = set()
    firmwares: set[str] = set()
    for item in _require_list_of_mapping(raw, "printers"):
        printer_id = _require_str(item, "id")
        soc_file_prefix = _require_str(item, "soc_file_prefix")
        firmware = _require_unique_str_list(item, "firmware", non_empty=True)
        key_prefix = _require_str(item, "firmware_key_prefix") if "firmware_key_prefix" in item else ""
        if printer_id in ids:
            raise ManifestValidationError(f"Duplicate printer id: {printer_id}")
        if any(not key.startswith(key_prefix) for key in firmware):
            raise ManifestValidationError(f"Printer {printer_id} firmware must start with its firmware_key_prefix.")
        if any(
            soc_file_prefix.startswith(prefix) or prefix.startswith(soc_file_prefix)
            for prefix in prefixes
        ):
            raise ManifestValidationError(
                f"Printer {printer_id} SOC file prefix overlaps another printer."
            )
        shared = firmwares.intersection(firmware)
        if shared:
            raise ManifestValidationError(
                f"Firmware {sorted(shared)[0]} is listed for more than one printer."
            )
        support = _require_str(item, "support") if "support" in item else "official"
        if support not in PRINTER_SUPPORT_LEVELS:
            raise ManifestValidationError(
                f"Printer {printer_id} support must be one of {', '.join(PRINTER_SUPPORT_LEVELS)}."
            )
        target_firmware = _parse_target_firmware(item, printer_id, soc_file_prefix, firmware, key_prefix)
        printer = PrinterSpec(
            id=printer_id,
            display_name=_require_str(item, "display_name"),
            soc_file_prefix=soc_file_prefix,
            firmware=firmware,
            stock_snapshots=_validate_relative_path(
                _require_str(item, "stock_snapshots"), allowed_roots=("stock",)
            ),
            macros=_validate_relative_path(_require_str(item, "macros"), allowed_roots=("klipper",)),
            target_firmware=target_firmware,
            firmware_key_prefix=key_prefix,
            restore_sets=_parse_restore_sets(item, printer_id, soc_file_prefix, firmware, key_prefix,
                                             target_firmware),
            support=support,
            preflight=_parse_preflight(_require_mapping(item, "preflight")) if "preflight" in item else None,
            patches=_parse_patches(_require_mapping(item, "patches"), firmware) if "patches" in item else None,
        )
        ids.add(printer.id)
        prefixes.add(printer.soc_file_prefix)
        firmwares.update(printer.firmware)
        printers.append(printer)
    if not printers:
        raise ManifestValidationError("Manifest must define at least one printer.")
    return tuple(printers)


# QIDI packages come only from this project's mirrors of QIDI's releases.
QIDI_PACKAGE_MIRRORS = frozenset({
    "thelegendtubaguy/Qidi-Max4-Defaults",
    "thelegendtubaguy/Qidi-Plus5-Defaults",
    "thelegendtubaguy/Qidi-Smart5-Defaults",
})
_QIDI_VERSION = re.compile(r"^\d{2}\.\d{2}\.\d{2}\.\d{2}$")
# Board firmware versions; the Smart 5 mainboard's last part has three digits (02.01.01.110).
_BOARD_VERSION = re.compile(r"^\d{2}\.\d{2}\.\d{2}\.\d{2,3}$")
# Boards every QIDI package carries; the closed-loop drivers are the Max 4's only.
_REQUIRED_PACKAGE_BOARDS = ("mcu", "thr", "box")


def _firmware_order(version: str) -> tuple[int, ...]:
    if not _QIDI_VERSION.match(version):
        raise ManifestValidationError(f"Firmware version is not a QIDI version: {version}")
    return tuple(int(part) for part in version.split("."))


# The target is the printer's newest supported firmware, so a newer one stays unsupported, and every older one updates
# to it. The mirror's release tag records the archive's SHA-256, and QIDI names the archive after the printer and
# firmware, so the pinned identity must agree with both.
def _parse_target_firmware(
    item: dict[str, Any], printer_id: str, soc_file_prefix: str, firmware: tuple[str, ...], key_prefix: str = ""
) -> TargetFirmwareSpec:
    raw = _require_mapping(item, "target_firmware")
    # A firmware key, as in the printer's firmware list; QIDI's own version names the mirror release and archive.
    version = _require_str(raw, "version")
    qidi_version = version[len(key_prefix):]
    if version not in firmware or max(firmware, key=lambda key: _firmware_order(key[len(key_prefix):])) != version:
        raise ManifestValidationError(
            f"Printer {printer_id} target firmware must be its newest listed firmware."
        )
    mirror = _require_str(raw, "mirror")
    if mirror not in QIDI_PACKAGE_MIRRORS:
        raise ManifestValidationError(f"Printer {printer_id} target firmware must come from a project mirror.")
    sha256 = _require_sha256(raw, "sha256")
    release = _require_str(raw, "release")
    if release != f"qidi-{printer_id}-firmware-{qidi_version}-{sha256}":
        raise ManifestValidationError(
            f"Printer {printer_id} target firmware release must be the mirror's release of {version} with its SHA-256."
        )
    archive = _require_str(raw, "archive")
    package_prefix = soc_file_prefix[: -len("SOC_")] if soc_file_prefix.endswith("SOC_") else soc_file_prefix
    if not (archive.startswith(f"{package_prefix}{qidi_version}_") and archive.endswith(".zip")) or "/" in archive:
        raise ManifestValidationError(
            f"Printer {printer_id} target firmware archive is not QIDI's {package_prefix}{qidi_version} package."
        )
    size = raw.get("size")
    if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
        raise ManifestValidationError(f"Printer {printer_id} target firmware size must be a positive integer.")
    key = f"printers.{printer_id}.target_firmware"
    boards = _parse_package_boards(raw.get("boards"), f"{key}.boards", single=True)
    update_raw = _require_mapping(raw, "update_from")
    if set(update_raw) != set(firmware) - {version}:
        raise ManifestValidationError(
            f"{key}.update_from must list every other firmware of printer {printer_id}."
        )
    update_from = tuple(
        (older, _parse_package_boards(update_raw[older], f"{key}.update_from.{older}", single=False))
        for older in firmware
        if older != version
    )
    for older, older_boards in update_from:
        if set(older_boards.boards) != set(boards.boards):
            raise ManifestValidationError(
                f"{key}.update_from.{older} must name the same boards as the target firmware."
            )
    # The closed-loop driver image the run sends, pinned exactly, for a package that carries the drivers.
    image = raw.get("closed_loop_image")
    if (image is None) != (not boards.get("closed_loop")):
        raise ManifestValidationError(f"{key}.closed_loop_image must be given exactly when the package carries "
                                      "closed-loop drivers.")
    if image is not None:
        image_raw = image if isinstance(image, dict) else {}
        image_size = image_raw.get("size")
        if set(image_raw) != {"size", "sha256"} or isinstance(image_size, bool) or not isinstance(image_size, int) \
                or image_size <= 0:
            raise ManifestValidationError(f"{key}.closed_loop_image must give the image's size and sha256.")
        image = ImagePin(size=image_size, sha256=_require_sha256(image_raw, "sha256"))
    return TargetFirmwareSpec(
        version=version,
        mirror=mirror,
        release=release,
        archive=archive,
        sha256=sha256,
        size=size,
        boards=boards,
        update_from=update_from,
        closed_loop_image=image,
        qidi_version=qidi_version if key_prefix else "",
    )


_RESTORE_SET_NAME = re.compile(r"^(\d{2}\.\d{2}\.\d{2}\.\d{2})(?:_(\d{8}))?$")
_RESTORE_RELEASE_SUFFIX = re.compile(r"^(?:-[0-9a-f]{64})?$")
RESTORE_MANIFEST_NAME = "firmware_manifest.json"
# Names the USB hand-off keeps for itself in a restore set's folder.
_RESTORE_RESERVED_NAMES = frozenset({"SHA256SUMS"})


# The USB hand-off restores QIDI's update folder from these sets, and the drive image carries them, so every listed
# firmware needs one, each comes from the printer's mirror, and none carries the system package, which the drive carries
# only for the target firmware, as the target package itself. The target firmware's set comes from the target archive.
def _parse_restore_sets(
    item: dict[str, Any], printer_id: str, soc_file_prefix: str, firmware: tuple[str, ...], key_prefix: str,
    target: TargetFirmwareSpec,
) -> tuple[RestoreSet, ...]:
    key = f"printers.{printer_id}.restore_sets"
    raw = item.get("restore_sets")
    if not isinstance(raw, dict) or not raw:
        raise ManifestValidationError(f"{key} must map each package of every listed firmware to its files.")
    package_prefix = soc_file_prefix[: -len("SOC_")] if soc_file_prefix.endswith("SOC_") else soc_file_prefix
    sets: list[RestoreSet] = []
    for name in sorted(raw):
        match = _RESTORE_SET_NAME.match(str(name))
        entry = raw[name]
        if match is None or not isinstance(entry, dict) or set(entry) != {"release", "archive", "files"}:
            raise ManifestValidationError(f"{key}.{name} must be named by a QIDI version, with _<date> where QIDI "
                                          "published it twice, and give release, archive, and files.")
        version, date = match.groups()
        firmware_key = key_prefix + version
        if firmware_key not in firmware:
            raise ManifestValidationError(f"{key}.{name} is not a listed firmware of printer {printer_id}.")
        release = _require_str(entry, "release")
        tag = f"qidi-{printer_id}-firmware-{version}"
        if not release.startswith(tag) or not _RESTORE_RELEASE_SUFFIX.match(release[len(tag):]):
            raise ManifestValidationError(f"{key}.{name} release must be the mirror's release of {version}.")
        archive = _require_str(entry, "archive")
        stem = f"{package_prefix}{version}_{date}_" if date else f"{package_prefix}{version}_"
        if not (archive.startswith(stem) and archive.endswith(".zip")) or "/" in archive:
            raise ManifestValidationError(f"{key}.{name} archive is not QIDI's {stem[:-1]} package.")
        files_raw = entry["files"]
        if not isinstance(files_raw, dict) or RESTORE_MANIFEST_NAME not in files_raw:
            raise ManifestValidationError(f"{key}.{name}.files must pin {RESTORE_MANIFEST_NAME} and its board images.")
        files: list[tuple[str, ImagePin]] = []
        for file_name in sorted(files_raw):
            pin = files_raw[file_name]
            size = pin.get("size") if isinstance(pin, dict) else None
            if (
                not isinstance(file_name, str)
                or not file_name
                or "/" in file_name
                or "\\" in file_name
                or file_name.startswith(".")
                or file_name in _RESTORE_RESERVED_NAMES
                or file_name.startswith(soc_file_prefix)
                or set(pin) != {"size", "sha256"}
                or isinstance(size, bool)
                or not isinstance(size, int)
                or size <= 0
            ):
                raise ManifestValidationError(f"{key}.{name}.files.{file_name} must be a plain file name other than "
                                              "the system package, with its size and sha256.")
            files.append((file_name, ImagePin(size=size, sha256=_require_sha256(pin, "sha256"))))
        sets.append(RestoreSet(name=name, firmware=firmware_key, mirror=target.mirror, release=release,
                               archive=archive, files=tuple(files)))
    for listed in firmware:
        named = [restore_set for restore_set in sets if restore_set.firmware == listed]
        if not named:
            raise ManifestValidationError(f"{key} has no set for firmware {listed}.")
        if len(named) > 1 and any("_" not in restore_set.name for restore_set in named):
            raise ManifestValidationError(f"{key}: every set of firmware {listed}, published more than once, must be "
                                          "named with its package's date.")
    if not any(restore_set.archive == target.archive and restore_set.release == target.release for restore_set in sets):
        raise ManifestValidationError(f"{key} must have a set from the target firmware's archive.")
    return tuple(sets)


def _parse_package_boards(raw: Any, key: str, *, single: bool) -> PackageBoards:
    if not isinstance(raw, dict):
        raise ManifestValidationError(f"Expected mapping at {key}.")
    versions: list[tuple[str, tuple[str, ...]]] = []
    for board in PACKAGE_BOARDS:
        if board not in raw:
            continue
        value = raw[board]
        entries = (value,) if isinstance(value, str) else tuple(value) if isinstance(value, list) else ()
        if (
            not entries
            or (single and len(entries) != 1)
            or len(set(entries)) != len(entries)
            or not all(isinstance(entry, str) and _BOARD_VERSION.match(entry) for entry in entries)
        ):
            raise ManifestValidationError(
                f"Expected {'one QIDI version' if single else 'QIDI versions'} at {key}.{board}."
            )
        versions.append((board, entries))
    unknown = set(raw) - set(PACKAGE_BOARDS)
    missing = set(_REQUIRED_PACKAGE_BOARDS) - set(raw)
    if unknown or missing:
        raise ManifestValidationError(f"{key} must name the boards {', '.join(PACKAGE_BOARDS)}, with "
                                      f"{', '.join(_REQUIRED_PACKAGE_BOARDS)} required.")
    return PackageBoards(versions=tuple(versions))


def _parse_extra_modules(install_raw: dict[str, Any]) -> tuple[ExtraModuleSpec, ...]:
    entries = install_raw.get("extra_modules", [])
    if not isinstance(entries, list):
        raise ManifestValidationError("Expected list at install.extra_modules.")
    modules: list[ExtraModuleSpec] = []
    ids: set[str] = set()
    destinations: set[str] = set()
    for item in entries:
        if not isinstance(item, dict):
            raise ManifestValidationError(
                "Expected mapping entries at install.extra_modules."
            )
        module_id = _require_str(item, "id")
        if module_id in ids:
            raise ManifestValidationError(f"Duplicate extra module id: {module_id}")
        ids.add(module_id)
        destination = _validate_relative_path(
            _require_str(item, "destination"), allowed_roots=("klippy",)
        )
        if not destination.endswith(".py"):
            raise ManifestValidationError(
                f"Extra module destination must be a .py file: {destination}"
            )
        if destination in destinations:
            raise ManifestValidationError(
                f"Duplicate extra module destination: {destination}"
            )
        destinations.add(destination)
        modules.append(
            ExtraModuleSpec(
                id=module_id,
                source=_validate_relative_path(
                    _require_str(item, "source"), allowed_roots=("klipper",)
                ),
                destination=destination,
            )
        )
    return tuple(modules)


def _parse_source_patches(install_raw: dict[str, Any], firmware: FirmwareSpec) -> tuple[SourcePatchSpec, ...]:
    entries = install_raw.get("source_patches", [])
    if not isinstance(entries, list):
        raise ManifestValidationError("Expected list at install.source_patches.")
    patches: list[SourcePatchSpec] = []
    ids: set[str] = set()
    destinations: set[str] = set()
    for item in entries:
        if not isinstance(item, dict):
            raise ManifestValidationError("Source patch entries must be mappings.")
        patch_id = _require_str(item, "id")
        source = _validate_relative_path(_require_str(item, "source"), allowed_roots=("klipper",))
        destination = _validate_relative_path(_require_str(item, "destination"), allowed_roots=("klippy",))
        if not destination.startswith("klippy/extras/"):
            raise ManifestValidationError("Source patch destinations must stay under klippy/extras/.")
        if patch_id in ids or destination in destinations:
            raise ManifestValidationError("Source patch IDs and destinations must be unique.")
        ids.add(patch_id)
        destinations.add(destination)
        variants = tuple(
            SourcePatchVariantSpec(
                firmware=_require_str(variant, "firmware"),
                source=_validate_relative_path(
                    variant.get("source", source), allowed_roots=("klipper",)
                ),
                expected_sha256=_require_sha256(variant, "expected_sha256"),
                desired_sha256=_require_sha256(variant, "desired_sha256"),
            )
            for variant in _require_list_of_mapping(item, "variants")
        )
        covered_firmwares = {variant.firmware for variant in variants}
        if covered_firmwares != set(firmware.supported):
            raise ManifestValidationError(
                f"Source patch {patch_id} must define at least one variant per supported firmware."
            )
        expected_keys = {
            (variant.firmware, variant.expected_sha256) for variant in variants
        }
        desired_keys = {
            (variant.firmware, variant.desired_sha256) for variant in variants
        }
        if len(expected_keys) != len(variants):
            raise ManifestValidationError(
                f"Source patch {patch_id} has duplicate firmware stock hashes."
            )
        if len(desired_keys) != len(variants):
            raise ManifestValidationError(
                f"Source patch {patch_id} has duplicate firmware desired hashes."
            )
        patches.append(SourcePatchSpec(id=patch_id, source=source, destination=destination, variants=variants))
    return tuple(patches)


def source_patch_variants_for_firmware(
    patch: SourcePatchSpec, firmware_version: str
) -> tuple[SourcePatchVariantSpec, ...]:
    matches = tuple(
        variant for variant in patch.variants if variant.firmware == firmware_version
    )
    if not matches:
        raise ManifestValidationError(
            f"Source patch {patch.id} does not support firmware {firmware_version}."
        )
    return matches


# Add-on ids name directories, systemd units, and URL paths.
_ADDON_ID = re.compile(r"^[a-z][a-z0-9-]{0,31}$")


def _parse_addons(raw: dict[str, Any], *, zram_swap: SystemZramSwapSpec | None = None) -> AddonsSpec | None:
    if "addons" not in raw:
        return None
    addons_raw = _require_mapping(raw, "addons")
    catalog: list[AddonSpec] = []
    for item in _require_list_of_mapping(addons_raw, "catalog"):
        addon_id = _require_str(item, "id")
        if not _ADDON_ID.match(addon_id):
            raise ManifestValidationError(f"Invalid add-on id: {addon_id}")
        if any(addon.id == addon_id for addon in catalog):
            raise ManifestValidationError(f"Duplicate add-on id: {addon_id}")
        download = item.get("download", False)
        if not isinstance(download, bool):
            raise ManifestValidationError(f"Expected a boolean at addons.catalog.{addon_id}.download.")
        wheels = tuple(
            _addon_artifact(wheel, f"addons.catalog.{addon_id}.wheels")
            for wheel in (_require_list_of_mapping(item, "wheels") if "wheels" in item or not download else ())
        )
        if not wheels and not download:
            raise ManifestValidationError(f"Expected non-empty list at addons.catalog.{addon_id}.wheels.")
        if "sdists" in item and not wheels:
            raise ManifestValidationError(f"addons.catalog.{addon_id}.sdists needs wheels to build with.")
        kernel_modules = tuple(
            _parse_kernel_module(module)
            for module in (_require_list_of_mapping(item, "kernel_modules") if "kernel_modules" in item else ())
        )
        names = [module.name for module in kernel_modules]
        if len(set(names)) != len(names):
            raise ManifestValidationError(f"addons.catalog.{addon_id}.kernel_modules must name each module once.")
        if kernel_modules and zram_swap is None:
            raise ManifestValidationError(f"addons.catalog.{addon_id}.kernel_modules needs system_optimizations.zram_swap's kernel builds.")
        catalog.append(
            AddonSpec(
                id=addon_id,
                version=_require_str(item, "version"),
                source=_addon_artifact(_require_mapping(item, "source"), f"addons.catalog.{addon_id}.source"),
                wheels=wheels,
                sdists=tuple(
                    _addon_artifact(sdist, f"addons.catalog.{addon_id}.sdists")
                    for sdist in (_require_list_of_mapping(item, "sdists") if "sdists" in item else ())
                ),
                download=download,
                kernel_modules=kernel_modules,
                kernel_release=zram_swap.kernel_release if kernel_modules else "",
                kernel_versions=zram_swap.kernel_versions if kernel_modules else (),
            )
        )
    return AddonsSpec(
        pip_wheel=_addon_artifact(_require_mapping(addons_raw, "pip_wheel"), "addons.pip_wheel"),
        catalog=tuple(catalog),
    )


def _addon_artifact(item: Any, key: str) -> SystemWheelSpec:
    _ensure_mapping_entry(item, key)
    return SystemWheelSpec(
        url=_validate_https_url(_require_str(item, "url")),
        archive=_validate_relative_path(_require_str(item, "archive"), allowed_roots=("addons",)),
        sha256=_require_sha256(item, "sha256"),
    )


def _parse_system_optimizations(raw: dict[str, Any]) -> SystemOptimizationsSpec | None:
    system_raw = raw.get("system_optimizations")
    if system_raw is None:
        return None
    if not isinstance(system_raw, dict):
        raise ManifestValidationError("Expected mapping at system_optimizations.")

    dns_raw = _require_mapping(system_raw, "dns")
    apt_raw = _require_mapping(system_raw, "apt_sources")
    services_raw = _require_mapping(system_raw, "services")
    gifs_raw = _require_mapping(system_raw, "qidiclient_static_gifs")
    moonraker_metadata_raw = _require_mapping(system_raw, "moonraker_metadata_3mf")
    moonraker_file_manager_raw = _require_mapping(system_raw, "moonraker_file_manager")
    fluidd_box_raw = _require_mapping(system_raw, "fluidd_box_filament_ids")
    fluidd_build_raw = _require_mapping(system_raw, "fluidd_build")
    valve_oil_ui_raw = _require_mapping(system_raw, "valve_oil_ui")
    speedups_raw = _require_mapping(system_raw, "moonraker_speedups")
    wheels_raw = speedups_raw.get("wheels")
    if not isinstance(wheels_raw, list) or not wheels_raw:
        raise ManifestValidationError("Expected non-empty list at moonraker_speedups.wheels.")
    zram_raw = _require_mapping(system_raw, "zram_swap")
    klipper_box_raw = _require_mapping(system_raw, "klipper_box_config")
    klipper_print_stats_raw = _require_mapping(system_raw, "klipper_print_stats_manager")
    filament_config_raw = _require_mapping(system_raw, "fluidd_filament_config")
    rockchip_raw = _require_mapping(system_raw, "rockchip_root_sync")
    optional_raw = services_raw.get("optional_disable", [])
    if not isinstance(optional_raw, list):
        raise ManifestValidationError("Expected list at optional_disable.")

    return SystemOptimizationsSpec(
        enabled_by_default=_require_bool(system_raw, "enabled_by_default"),
        dns=SystemDnsSpec(
            resolv_conf=_validate_absolute_path(_require_str(dns_raw, "resolv_conf")),
            resolvconf_head=_validate_absolute_path(_require_str(dns_raw, "resolvconf_head")),
            resolvconf_tail=_validate_absolute_path(_require_str(dns_raw, "resolvconf_tail")),
            target_symlink=_validate_absolute_path(_require_str(dns_raw, "target_symlink")),
            fallback_nameservers=_require_unique_str_list(
                dns_raw, "fallback_nameservers", non_empty=True
            ),
        ),
        apt_sources=SystemAptSourcesSpec(
            file=_validate_absolute_path(_require_str(apt_raw, "file")),
            content=_require_str(apt_raw, "content"),
        ),
        services=SystemServicesSpec(
            disable=_require_unique_str_list(services_raw, "disable"),
            optional_disable=tuple(
                SystemOptionalServiceSpec(
                    id=_require_str(item, "id"),
                    service=_require_str(item, "service"),
                    prompt=_require_str(item, "prompt"),
                )
                for item in optional_raw
                if _ensure_mapping_entry(item, "optional_disable")
            ),
        ),
        qidiclient_static_gifs=SystemQidiClientStaticGifsSpec(
            archive=_validate_relative_path(
                _require_str(gifs_raw, "archive"), allowed_roots=("system",)
            ),
            sha256=_require_sha256(gifs_raw, "sha256"),
            destination=_validate_absolute_path(_require_str(gifs_raw, "destination")),
            restart_service=_require_str(gifs_raw, "restart_service"),
        ),
        moonraker_metadata_3mf=SystemMoonrakerMetadata3mfSpec(
            file=_validate_absolute_path(_require_str(moonraker_metadata_raw, "file")),
            restart_service=_require_str(moonraker_metadata_raw, "restart_service"),
        ),
        moonraker_file_manager=SystemMoonrakerMetadata3mfSpec(
            file=_validate_absolute_path(_require_str(moonraker_file_manager_raw, "file")),
            restart_service=_require_str(moonraker_file_manager_raw, "restart_service"),
        ),
        fluidd_box_filament_ids=SystemFluiddBundleSpec(
            file=_validate_absolute_path(_require_str(fluidd_box_raw, "file")),
            service_worker=_validate_absolute_path(_require_str(fluidd_box_raw, "service_worker")),
        ),
        fluidd_build=SystemFluiddBuildSpec(
            version=_require_str(fluidd_build_raw, "version"),
            url=_validate_https_url(_require_str(fluidd_build_raw, "url")),
            archive=_validate_relative_path(_require_str(fluidd_build_raw, "archive"), allowed_roots=("system",)),
            sha256=_require_sha256(fluidd_build_raw, "sha256"),
        ),
        valve_oil_ui=SystemValveOilUiSpec(
            source=_validate_relative_path(_require_str(valve_oil_ui_raw, "source"), allowed_roots=("ui",)),
            archive=_validate_relative_path(_require_str(valve_oil_ui_raw, "archive"), allowed_roots=("system",)),
            sha256=_require_sha256(valve_oil_ui_raw, "sha256") if "sha256" in valve_oil_ui_raw else None,
        ),
        moonraker_speedups=SystemMoonrakerSpeedupsSpec(
            wheels=tuple(
                SystemWheelSpec(
                    url=_validate_https_url(_require_str(item, "url")),
                    archive=_validate_relative_path(_require_str(item, "archive"), allowed_roots=("system",)),
                    sha256=_require_sha256(item, "sha256"),
                )
                for item in wheels_raw
                if _ensure_mapping_entry(item, "moonraker_speedups.wheels")
            ),
        ),
        zram_swap=_parse_zram_swap(zram_raw),
        klipper_box_config=SystemMoonrakerMetadata3mfSpec(
            file=_validate_absolute_path(_require_str(klipper_box_raw, "file")),
            restart_service=_require_str(klipper_box_raw, "restart_service"),
        ),
        klipper_print_stats_manager=SystemMoonrakerMetadata3mfSpec(
            file=_validate_absolute_path(_require_str(klipper_print_stats_raw, "file")),
            restart_service=_require_str(klipper_print_stats_raw, "restart_service"),
        ),
        fluidd_filament_config=SystemFluiddFilamentConfigSpec(
            link=_validate_filament_config_link(_require_str(filament_config_raw, "link")),
            target=_validate_absolute_path(_require_str(filament_config_raw, "target")),
        ),
        rockchip_root_sync=_parse_rockchip_root_sync(rockchip_raw),
        klipper_tree=_parse_klipper_tree(_require_mapping(system_raw, "klipper_tree")),
    )


# A path under QIDI's klippy/ the installer reads and copies from: plain names, no way out of the folder.
_QIDI_MODULE_PATH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*\.so")


def _parse_klipper_tree(raw: dict[str, Any]) -> SystemKlipperTreeSpec:
    key = "system_optimizations.klipper_tree.qidi_modules"
    modules_raw = raw.get("qidi_modules")
    if not isinstance(modules_raw, dict) or set(raw) != {"qidi_modules"}:
        raise ManifestValidationError(f"{key} must map firmware to QIDI's compiled modules.")
    entries: list[tuple[str, tuple[tuple[str, ImagePin], ...]]] = []
    for firmware in sorted(modules_raw):
        files_raw = modules_raw[firmware]
        if not isinstance(firmware, str) or not isinstance(files_raw, dict) or not files_raw:
            raise ManifestValidationError(f"{key}.{firmware} must list QIDI's compiled modules.")
        files: list[tuple[str, ImagePin]] = []
        for path in sorted(files_raw):
            pin = files_raw[path]
            size = pin.get("size") if isinstance(pin, dict) else None
            if (
                not isinstance(path, str)
                or not _QIDI_MODULE_PATH.fullmatch(path)
                or ".." in PurePosixPath(path).parts
                or path == "chelper/c_helper.so"
                or set(pin) != {"size", "sha256"}
                or isinstance(size, bool)
                or not isinstance(size, int)
                or size <= 0
            ):
                raise ManifestValidationError(f"{key}.{firmware}.{path} must be a module under klippy/, other than "
                                              "chelper/c_helper.so, with its size and sha256.")
            files.append((path, ImagePin(size=size, sha256=_require_sha256(pin, "sha256"))))
        entries.append((firmware, tuple(files)))
    return SystemKlipperTreeSpec(qidi_modules=tuple(entries))


def _parse_zram_swap(raw: dict[str, Any]) -> SystemZramSwapSpec:
    # Every value lands in the root-run boot script, so each is restricted to characters it can carry unquoted or
    # inside single quotes.
    kernel_release = _require_str(raw, "kernel_release")
    kernel_versions = tuple(_require_list_of_str(raw, "kernel_versions"))
    if (
        not kernel_versions
        or len(set(kernel_versions)) != len(kernel_versions)
        or not re.fullmatch(r"[A-Za-z0-9._+-]+", kernel_release)
        or not all(re.fullmatch(r"[A-Za-z0-9#:._+ -]+", version) for version in kernel_versions)
    ):
        raise ManifestValidationError("zram_swap kernel identity is empty, repeated, or contains unsupported characters.")
    modules = tuple(_parse_kernel_module(item) for item in _require_list_of_mapping(raw, "modules"))
    names = [module.name for module in modules]
    if not modules or len(set(names)) != len(names):
        raise ManifestValidationError("zram_swap.modules must name each module once.")
    algorithm = _require_str(raw, "algorithm")
    if not re.fullmatch(r"[a-z0-9-]+", algorithm):
        raise ManifestValidationError("zram_swap.algorithm is invalid.")
    size_mb = _require_int(raw, "size_mb")
    swappiness = _require_int(raw, "swappiness")
    page_cluster = _require_int(raw, "page_cluster")
    if size_mb <= 0 or not 0 <= swappiness <= 100 or not 0 <= page_cluster <= 10:
        raise ManifestValidationError("zram_swap size, swappiness, or page_cluster is out of range.")
    return SystemZramSwapSpec(
        kernel_release=kernel_release,
        kernel_versions=kernel_versions,
        modules=modules,
        size_mb=size_mb,
        algorithm=algorithm,
        swappiness=swappiness,
        page_cluster=page_cluster,
    )


def _parse_kernel_module(item: Any) -> SystemKernelModuleSpec:
    # Module names land in root-run scripts unquoted.
    _ensure_mapping_entry(item, "kernel module")
    name = _require_str(item, "name")
    if not re.fullmatch(r"[a-z0-9_]+", name):
        raise ManifestValidationError(f"Kernel module names are lowercase letters, digits, and underscores: {name}")
    return SystemKernelModuleSpec(
        name=name,
        archive=_validate_relative_path(_require_str(item, "archive"), allowed_roots=("system",)),
        sha256=_require_sha256(item, "sha256"),
    )


def _parse_rockchip_root_sync(raw: dict[str, Any]) -> SystemRockchipRootSyncSpec:
    operation_id = _require_str(raw, "id")
    if operation_id != "rockchip_root_sync":
        raise ManifestValidationError("system_optimizations.rockchip_root_sync.id must be rockchip_root_sync.")
    unit = _require_str(raw, "unit")
    if unit != "rockchip.service":
        raise ManifestValidationError("Rockchip operation unit must be rockchip.service.")
    mount_target = _validate_absolute_path(_require_str(raw, "mount_target"))
    if mount_target != "/":
        raise ManifestValidationError("Rockchip operation mount_target must be /.")
    unit_markers = _require_unique_str_list(raw, "defective_unit_markers", non_empty=True)
    script_markers = _require_unique_str_list(raw, "defective_script_markers", non_empty=True)
    ordered_markers = _require_unique_str_list(raw, "ordered_script_markers", non_empty=True)
    desired_exec_start = _validate_absolute_path(_require_str(raw, "desired_exec_start"))
    vendor_exec_start = _validate_absolute_path(_require_str(raw, "vendor_exec_start"))
    dropin_content = _require_str(raw, "dropin_content")
    expected_dropin = f"[Service]\nExecStart=\nExecStart={desired_exec_start}\n"
    if dropin_content != expected_dropin:
        raise ManifestValidationError("Rockchip drop-in content must contain only the declared ExecStart reset and desired command.")
    if any(marker not in script_markers for marker in ordered_markers):
        raise ManifestValidationError("Rockchip ordered_script_markers must also appear in defective_script_markers.")
    return SystemRockchipRootSyncSpec(
        id=operation_id,
        unit=unit,
        unit_file=_validate_absolute_path(_require_str(raw, "unit_file")),
        script=_validate_absolute_path(_require_str(raw, "script")),
        dropin=_validate_absolute_path(_require_str(raw, "dropin")),
        dropin_content=dropin_content,
        mount_target=mount_target,
        defective_unit_markers=unit_markers,
        defective_script_markers=script_markers,
        ordered_script_markers=ordered_markers,
        vendor_exec_start=vendor_exec_start,
        desired_exec_start=desired_exec_start,
    )



def patch_applies_to_firmware(patch: PatchSpec | SectionPatchSpec, firmware_version: str) -> bool:
    return any(firmware_version in variant.firmwares for variant in patch.variants)


def active_patch_entries(manifest: Manifest, firmware_version: str):
    patch_set = manifest.patches_for_firmware(firmware_version)
    return tuple(
        patch
        for patch in (*patch_set.set_options, *patch_set.delete_sections)
        if patch_applies_to_firmware(patch, firmware_version)
    )


def select_patch_variant(patch: PatchSpec | SectionPatchSpec, firmware_version: str):
    matches = [
        variant
        for variant in patch.variants
        if firmware_version in variant.firmwares
    ]
    if len(matches) != 1:
        raise ManifestValidationError(
            f"Patch {patch.id} does not have exactly one variant for firmware {firmware_version}."
        )
    return matches[0]


def validate_relative_path(path: str, *, allowed_roots: Iterable[str]) -> str:
    return _validate_relative_path(path, allowed_roots=tuple(allowed_roots))


def _validate_patch_variant_coverage(
    patch: PatchSpec | SectionPatchSpec, supported_firmwares: tuple[str, ...]
) -> None:
    covered: set[str] = set()
    for variant in patch.variants:
        for firmware_version in variant.firmwares:
            if firmware_version not in supported_firmwares:
                raise ManifestValidationError(
                    f"Patch {patch.id} references unsupported firmware {firmware_version}."
                )
            if firmware_version in covered:
                raise ManifestValidationError(
                    f"Patch {patch.id} defines multiple variants for firmware {firmware_version}."
                )
            covered.add(firmware_version)
    if not covered:
        raise ManifestValidationError(f"Patch {patch.id} must define at least one firmware variant.")


def _validate_relative_path(path: str, *, allowed_roots: tuple[str, ...]) -> str:
    if not isinstance(path, str) or not path:
        raise ManifestValidationError("Path values must be non-empty strings.")
    pure = PurePosixPath(path)
    if pure.is_absolute() or any(part == ".." for part in pure.parts):
        raise ManifestValidationError(f"Path is not allowed: {path}")
    if not pure.parts or pure.parts[0] not in allowed_roots:
        allowed = ", ".join(allowed_roots)
        raise ManifestValidationError(f"Path must start with one of {allowed}: {path}")
    return pure.as_posix()


def _validate_https_url(url: str) -> str:
    if not url.startswith("https://") or any(char.isspace() for char in url):
        raise ManifestValidationError(f"Expected an https URL: {url}")
    return url


def _validate_filament_config_link(path: str) -> str:
    link = _validate_relative_path(path, allowed_roots=("config",))
    # Config backups refuse unlisted symlinks, so the link must be one they preserve.
    if PurePosixPath(link).relative_to("config").as_posix() not in CONFIG_BACKUP_IGNORED_SYMLINKS:
        raise ManifestValidationError(f"Filament config link is not preserved by config backups: {path}")
    return link


def _validate_managed_tree_mode(mode: str) -> str:
    if mode != "mirror":
        raise ManifestValidationError(f"Unsupported managed tree mode: {mode}")
    return mode


def _validate_absolute_path(path: str) -> str:
    if not isinstance(path, str) or not path:
        raise ManifestValidationError("Path values must be non-empty strings.")
    pure = PurePosixPath(path)
    if not pure.is_absolute() or any(part == ".." for part in pure.parts):
        raise ManifestValidationError(f"Absolute path is not allowed: {path}")
    return pure.as_posix()



def _validate_tree_relative_path(path: str) -> str:
    if not isinstance(path, str) or not path:
        raise ManifestValidationError("Path values must be non-empty strings.")
    pure = PurePosixPath(path)
    if pure.is_absolute() or any(part == ".." for part in pure.parts):
        raise ManifestValidationError(f"Path is not allowed: {path}")
    if not pure.parts:
        raise ManifestValidationError(f"Path is not allowed: {path}")
    return pure.as_posix()



def _require_mapping(mapping: dict[str, Any], key: str) -> dict[str, Any]:
    value = mapping.get(key)
    if not isinstance(value, dict):
        raise ManifestValidationError(f"Expected mapping at {key}.")
    return value


def _require_str(mapping: dict[str, Any], key: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value:
        raise ManifestValidationError(f"Expected non-empty string at {key}.")
    return value


def _optional_maximum(item: dict[str, Any], patch_id: str) -> float | None:
    if "maximum" not in item:
        return None
    try:
        return float(_require_str(item, "maximum"))
    except ValueError:
        raise ManifestValidationError(f"Patch {patch_id} maximum must be a number.")


def _validate_patch_maximum(patch: PatchSpec) -> None:
    for variant in patch.variants:
        maximum = patch_variant_maximum(patch, variant)
        if maximum is None:
            continue
        try:
            desired = float(variant.desired)
        except ValueError:
            raise ManifestValidationError(
                f"Patch {patch.id} desired value must be a number when it has a maximum.")
        if desired > maximum:
            raise ManifestValidationError(
                f"Patch {patch.id} desired value is above its maximum.")


def patch_variant_maximum(patch: PatchSpec, variant: PatchVariantSpec) -> float | None:
    return variant.maximum if variant.maximum is not None else patch.maximum


def _require_int(mapping: dict[str, Any], key: str) -> int:
    value = mapping.get(key)
    if not isinstance(value, int):
        raise ManifestValidationError(f"Expected integer at {key}.")
    return value



def _require_bool(mapping: dict[str, Any], key: str) -> bool:
    value = mapping.get(key)
    if not isinstance(value, bool):
        raise ManifestValidationError(f"Expected boolean at {key}.")
    return value



def _ensure_mapping_entry(item: Any, key: str) -> bool:
    if not isinstance(item, dict):
        raise ManifestValidationError(f"Expected mapping entries at {key}.")
    return True



def _require_sha256(mapping: dict[str, Any], key: str) -> str:
    value = _require_str(mapping, key).lower()
    if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise ManifestValidationError(f"Expected SHA-256 hex string at {key}.")
    return value


def _require_list_of_mapping(mapping: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = mapping.get(key)
    if not isinstance(value, list):
        raise ManifestValidationError(f"Expected list at {key}.")
    result: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            raise ManifestValidationError(f"Expected mapping entries at {key}.")
        result.append(item)
    return result


def _require_list_of_str(mapping: dict[str, Any], key: str) -> list[str]:
    value = mapping.get(key)
    if not isinstance(value, list):
        raise ManifestValidationError(f"Expected list at {key}.")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item:
            raise ManifestValidationError(f"Expected string entries at {key}.")
        result.append(item)
    return result


def _optional_list_of_str(mapping: dict[str, Any], key: str) -> list[str]:
    value = mapping.get(key, [])
    if not isinstance(value, list):
        raise ManifestValidationError(f"Expected list at {key}.")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item:
            raise ManifestValidationError(f"Expected string entries at {key}.")
        result.append(item)
    return result



def _require_unique_str_list(
    mapping: dict[str, Any], key: str, *, non_empty: bool = False
) -> tuple[str, ...]:
    values = _require_list_of_str(mapping, key)
    if non_empty and not values:
        raise ManifestValidationError(f"Expected non-empty list at {key}.")
    if len(values) != len(set(values)):
        raise ManifestValidationError(f"Duplicate values are not allowed at {key}.")
    return tuple(values)
