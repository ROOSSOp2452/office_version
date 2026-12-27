"""Safe validation and inspection of OPC based Office documents."""
from hashlib import sha256
from io import BytesIO
from pathlib import PurePosixPath
import posixpath
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from django.conf import settings
from django.core.exceptions import ValidationError
from lxml import etree

from folio.office_names import safe_document_name, safe_folder

CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE_REL = {
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
    "http://purl.oclc.org/ooxml/officeDocument/relationships/officeDocument",
}
FORMATS = {
    ".docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml", "document", "wordprocessingml"),
    ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml", "workbook", "spreadsheetml"),
    ".xlsm": ("application/vnd.ms-excel.sheet.macroEnabled.main+xml", "workbook", "spreadsheetml"),
    ".pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml", "presentation", "presentationml"),
}
DEFAULT_PACKAGE_BYTES = 10 * 1024**2
DEFAULT_UNCOMPRESSED_BYTES = 64 * 1024**2
DEFAULT_ENTRY_COUNT = 4096
DEFAULT_ENTRY_BYTES = 32 * 1024**2


def _limit(setting, env_name, default):
    return max(1, int(getattr(settings, setting, default)))


def xml(data):
    node = etree.fromstring(data, parser=etree.XMLParser(resolve_entities=False, no_network=True,
                                                           load_dtd=False, huge_tree=False))
    if node.getroottree().docinfo.doctype:
        raise ValueError("XML document types are not allowed")
    return node


def resolve_relationship_target(source_part, target):
    """Resolve an OPC internal relationship target to a canonical package part.

    ``source_part`` is None for the package root relationship part. External
    relationship targets must be identified by the caller and are never passed
    here or fetched.
    """
    if not target or "\\" in target:
        raise ValueError("Unsafe relationship target")
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
        raise ValueError("Relationship target is not an internal package part")
    raw = unquote(parsed.path)
    if not raw or "\x00" in raw:
        raise ValueError("Unsafe relationship target")
    if raw.startswith("/"):
        combined = raw.lstrip("/")
    else:
        combined = posixpath.join(posixpath.dirname(source_part) if source_part else "", raw)
    resolved = posixpath.normpath(combined)
    if resolved in ("", ".", "..") or resolved.startswith("../") or resolved.startswith("/"):
        raise ValueError("Relationship target escapes the package")
    return resolved


def _validate_zip(name, data):
    ext = PurePosixPath(name).suffix.lower()
    if ext not in FORMATS:
        raise ValidationError("UNSUPPORTED_OFFICE_FORMAT: Choose a DOCX, XLSX, XLSM or PPTX document.")
    max_compressed = _limit("OFFICE_PACKAGE_MAX_COMPRESSED_BYTES", "OFFICE_PACKAGE_MAX_COMPRESSED_BYTES", DEFAULT_PACKAGE_BYTES)
    if len(data) > max_compressed:
        raise ValidationError("PACKAGE_SIZE_EXCEEDED: Compressed Office document exceeds the configured limit.")
    try:
        with ZipFile(BytesIO(data)) as package:
            entries = package.infolist()
            names = [entry.filename for entry in entries]
            if len(entries) > _limit("OFFICE_PACKAGE_MAX_ENTRIES", "OFFICE_PACKAGE_MAX_ENTRIES", DEFAULT_ENTRY_COUNT):
                raise ValidationError("PACKAGE_ENTRY_LIMIT_EXCEEDED: Office package contains too many ZIP entries.")
            if len(set(names)) != len(names):
                raise ValidationError("INVALID_OFFICE_PACKAGE: Office package contains duplicate ZIP entries.")
            max_entry = _limit("OFFICE_PACKAGE_MAX_ENTRY_BYTES", "OFFICE_PACKAGE_MAX_ENTRY_BYTES", DEFAULT_ENTRY_BYTES)
            max_total = _limit("OFFICE_PACKAGE_MAX_UNCOMPRESSED_BYTES", "OFFICE_PACKAGE_MAX_UNCOMPRESSED_BYTES", DEFAULT_UNCOMPRESSED_BYTES)
            total = 0
            for entry in entries:
                part = entry.filename
                if "\\" in part or part.startswith("/") or any(p in (".", "..") for p in part.split("/")):
                    raise ValidationError("INVALID_OFFICE_PACKAGE: Office package contains an unsafe ZIP path.")
                if entry.file_size > max_entry:
                    raise ValidationError("PACKAGE_SIZE_EXCEEDED: An Office package part exceeds the configured limit.")
                total += entry.file_size
                if total > max_total:
                    raise ValidationError("PACKAGE_SIZE_EXCEEDED: Expanded Office package exceeds the configured limit.")
            if package.testzip():
                raise ValidationError("INVALID_OFFICE_PACKAGE: ZIP checksum validation failed.")
            types = xml(package.read("[Content_Types].xml"))
            if types.tag != f"{{{CT_NS}}}Types":
                raise ValidationError("INVALID_CONTENT_TYPE: Missing OPC content type declarations.")
            rels = xml(package.read("_rels/.rels"))
            if rels.tag != f"{{{REL_NS}}}Relationships":
                raise ValidationError("INVALID_OFFICE_RELATIONSHIP: Invalid package relationships document.")
            roots = [rel for rel in rels if rel.get("Type") in OFFICE_REL]
            if len(roots) != 1 or roots[0].get("TargetMode", "Internal").lower() != "internal":
                raise ValidationError("INVALID_OFFICE_RELATIONSHIP: Package must contain one internal Office document relationship.")
            try:
                main = resolve_relationship_target(None, roots[0].get("Target", ""))
            except ValueError:
                raise ValidationError("INVALID_OFFICE_RELATIONSHIP: Office document relationship has an unsafe target.") from None
            if main not in names:
                raise ValidationError("INVALID_OFFICE_RELATIONSHIP: Office document relationship points to a missing part.")
            expected_type, root_name, schema = FORMATS[ext]
            try:
                from folio.opc import resolve_content_type
                declared = resolve_content_type(types, main)
            except ValueError:
                raise ValidationError("INVALID_CONTENT_TYPE: Ambiguous or invalid OPC content type declarations.") from None
            if not isinstance(declared, str) or declared.casefold() != expected_type.casefold():
                raise ValidationError("INVALID_CONTENT_TYPE: Main document part does not match the file extension.")
            root = xml(package.read(main))
            qname = etree.QName(root)
            namespaces = {f"http://schemas.openxmlformats.org/{schema}/2006/main",
                          f"http://purl.oclc.org/ooxml/{schema}/main"}
            if qname.localname != root_name or qname.namespace not in namespaces:
                raise ValidationError("INVALID_DOCUMENT_XML: Main document XML root or namespace is invalid.")
            # Validate every relationship target and XML part before treating
            # downstream parser errors as a non-blocking analysis limitation.
            from folio.opc import inspect
            inspect(data, max_parts=_limit("OFFICE_PACKAGE_MAX_ENTRIES", "OFFICE_PACKAGE_MAX_ENTRIES", DEFAULT_ENTRY_COUNT),
                    max_expanded=max_total, max_xml_part=max_entry)
    except ValidationError:
        raise
    except (BadZipFile, RuntimeError, KeyError, ValueError, etree.XMLSyntaxError, ZlibError, OSError, EOFError) as error:
        code = "ENCRYPTED_DOCUMENT_UNSUPPORTED" if isinstance(error, RuntimeError) and "password" in str(error).lower() else "INVALID_OFFICE_PACKAGE"
        raise ValidationError(f"{code}: Office package is damaged or incomplete.") from None


def validate_package(name, data):
    folder, _, leaf = name.rpartition("/")
    if not safe_folder(folder) or name.startswith("/") or not safe_document_name(leaf):
        raise ValidationError("INVALID_OFFICE_PACKAGE: Choose an Office document with a valid filename and path.")
    if len(data) > getattr(settings, "DOCUMENT_BYTES", DEFAULT_PACKAGE_BYTES):
        raise ValidationError("PACKAGE_SIZE_EXCEEDED: Document storage limit exceeded.")
    _validate_zip(name, data)


def parts(data):
    if not data:
        return {}
    with ZipFile(BytesIO(data)) as package:
        return {n: sha256(package.read(n)).digest() for n in package.namelist()}


def text_units(package, name):
    if not package or name not in package.namelist() or package.getinfo(name).file_size > 2 * 1024**2:
        return {}
    root = xml(package.read(name))
    if name.startswith("xl/worksheets/"):
        element = "c"
    elif name == "xl/sharedStrings.xml":
        element = "si"
    else:
        element = "p"
    units = {}
    for index, node in enumerate(root.iter("{*}" + element), 1):
        if index > 5000:
            break
        location = node.get("r") if element == "c" else None
        units[location or str(index)] = "".join(node.itertext()).strip()[:1000]
    return units


def text_changes(before, after, changes):
    from contextlib import ExitStack
    rows = []
    with ExitStack() as stack:
        old = stack.enter_context(ZipFile(BytesIO(before))) if before else None
        new = stack.enter_context(ZipFile(BytesIO(after))) if after else None
        for name, _ in changes:
            if name not in ("word/document.xml", "xl/sharedStrings.xml") and not (
                    name.endswith(".xml") and name.startswith(("xl/worksheets/sheet", "ppt/slides/slide"))):
                continue
            try:
                left, right = text_units(old, name), text_units(new, name)
            except (ValueError, etree.XMLSyntaxError):
                continue
            for location in dict.fromkeys((*left, *right)):
                if left.get(location) != right.get(location):
                    rows.append((name, location, left.get(location, ""), right.get(location, "")))
                    if len(rows) == 100:
                        return rows
    return rows


def diff(before, after):
    from folio.opc import compare as compare_opc
    try:
        result = compare_opc(before, after)
        rows = [(item["part"], item["action"]) for item in result["parts"]]
        if not result["binary_equal"] and not rows:
            rows.append(("[Binary SHA-256]", "Modified"))
        return rows
    except Exception:
        # A malformed/unsupported analysis record must not block access to
        # already admitted bytes; retain the conservative raw-part hash view.
        old, new = parts(before), parts(after)
        return [(name, "Added" if name not in old else "Removed" if name not in new else "Modified")
                for name in sorted(old.keys() | new.keys()) if old.get(name) != new.get(name)]
