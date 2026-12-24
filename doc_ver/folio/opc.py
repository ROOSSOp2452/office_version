"""Read-only OPC inspection and multi-level package comparison.

This module never serializes a package. Callers retain and store the original
bytes; the records here are disposable analysis output.
"""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import PurePosixPath
import posixpath
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZipFile

from lxml import etree

CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
REL_ID_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
STRICT_REL_ID_NS = "http://purl.oclc.org/ooxml/officeDocument/relationships"
MAX_PARTS = 4096
MAX_EXPANDED = 64 * 1024**2
MAX_XML_PART = 8 * 1024**2
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".svg", ".emf", ".wmf"}


@dataclass(frozen=True)
class Relationship:
    source: str | None
    rel_id: str
    rel_type: str
    target: str
    external: bool
    resolved: str | None


@dataclass
class Inspection:
    binary_sha256: str
    parts: dict
    relationships: tuple
    placements: tuple


def _xml(data):
    root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True,
                                                   load_dtd=False, huge_tree=False))
    if root.getroottree().docinfo.doctype:
        raise ValueError("XML DTD is not allowed in OPC analysis")
    return root


def _relationship_source(name):
    if name == "_rels/.rels":
        return None
    parent, leaf = posixpath.split(name)
    if posixpath.basename(parent) != "_rels" or not leaf.endswith(".rels"):
        raise ValueError("Invalid OPC relationship part path")
    source_leaf = leaf[:-5]
    if not source_leaf:
        raise ValueError("Invalid OPC relationship source")
    return posixpath.join(posixpath.dirname(parent), source_leaf)


def _resolve(source, target):
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or "\\" in target:
        raise ValueError("Invalid internal relationship target")
    raw = unquote(parsed.path)
    if not raw or "\x00" in raw:
        raise ValueError("Invalid internal relationship target")
    joined = raw.lstrip("/") if raw.startswith("/") else posixpath.join(
        posixpath.dirname(source) if source else "", raw)
    result = posixpath.normpath(joined)
    if result in ("", ".", "..") or result.startswith(("../", "/")):
        raise ValueError("Relationship target escapes package")
    return result


def _type_maps(root):
    if root.tag != f"{{{CT_NS}}}Types":
        raise ValueError("Invalid OPC content type declarations")
    defaults, overrides = {}, {}
    for item in root:
        if item.tag == f"{{{CT_NS}}}Default":
            extension = item.get("Extension", "").lstrip(".").casefold()
            if not extension or "/" in extension or "\\" in extension or extension in defaults:
                raise ValueError("Ambiguous OPC Default declaration")
            defaults[extension] = item.get("ContentType", "")
        elif item.tag == f"{{{CT_NS}}}Override":
            uri = item.get("PartName", "")
            parsed = urlsplit(uri)
            if (not uri.startswith("/") or parsed.scheme or parsed.netloc or parsed.query or parsed.fragment
                    or "\\" in uri):
                raise ValueError("Invalid OPC Override part name")
            name = unquote(parsed.path[1:])
            if not name or "\x00" in name or any(segment in (".", "..") for segment in name.split("/")):
                raise ValueError("Invalid OPC Override part name")
            if name in overrides:
                raise ValueError("Ambiguous OPC Override declaration")
            overrides[name] = item.get("ContentType", "")
    return defaults, overrides


def resolve_content_type(root, part_name):
    """Resolve an OPC part MIME type with part Override precedence."""
    defaults, overrides = _type_maps(root)
    if part_name in overrides:
        return overrides[part_name]
    extension = PurePosixPath(part_name).suffix.lstrip(".").casefold()
    return defaults.get(extension, "")


def inspect(data, max_parts=MAX_PARTS, max_expanded=MAX_EXPANDED, max_xml_part=MAX_XML_PART):
    """Inspect bounded package structure without parsing or rewriting unknown parts."""
    raw = bytes(data) if data else b""
    if not raw:
        return Inspection(sha256(raw).hexdigest(), {}, (), ())
    part_bytes, rel_names = {}, []
    with ZipFile(BytesIO(raw)) as archive:
        entries = archive.infolist()
        if len(entries) > max_parts or len({entry.filename for entry in entries}) != len(entries):
            raise ValueError("OPC part count or duplicate entry limit exceeded")
        total = 0
        for entry in entries:
            name = entry.filename
            if name.startswith("/") or "\\" in name or any(x in (".", "..") for x in name.split("/")):
                raise ValueError("Unsafe OPC part path")
            total += entry.file_size
            if total > max_expanded:
                raise ValueError("OPC expanded size limit exceeded")
            content = archive.read(name)
            part_bytes[name] = content
            if name.endswith(".rels"):
                rel_names.append(name)
    if "[Content_Types].xml" not in part_bytes:
        raise ValueError("Missing OPC content type declarations")
    type_root = _xml(part_bytes["[Content_Types].xml"])
    defaults, overrides = _type_maps(type_root)
    records = {}
    for name, content in part_bytes.items():
        extension = PurePosixPath(name).suffix.lstrip(".").casefold()
        mime = overrides.get(name, defaults.get(extension, ""))
        is_xml = name.endswith((".xml", ".rels")) or mime.casefold().endswith(("+xml", "/xml"))
        canonical = None
        if is_xml:
            if len(content) > max_xml_part:
                raise ValueError("OPC XML part exceeds analysis limit")
            canonical = etree.tostring(_xml(content), method="c14n", exclusive=True)
        lower_mime = mime.casefold()
        embedded = ("oleobject" in lower_mime or "package" in lower_mime or
                    PurePosixPath(name).suffix.casefold() in {".bin", ".ole"})
        records[name] = {"sha256": sha256(content).hexdigest(), "size": len(content),
                         "content_type": mime, "xml": canonical,
                         "image": lower_mime.startswith("image/") or extension in IMAGE_EXTENSIONS,
                         "embedded": embedded}
    relationships = []
    for name in rel_names:
        source = _relationship_source(name)
        root = _xml(part_bytes[name])
        if etree.QName(root).localname != "Relationships":
            raise ValueError("Invalid OPC relationships part")
        seen = set()
        for row in root:
            if not isinstance(row.tag, str) or etree.QName(row).localname != "Relationship":
                continue
            rid, target = row.get("Id", ""), row.get("Target", "")
            mode = row.get("TargetMode", "Internal").casefold()
            if not rid or rid in seen or not target or mode not in ("internal", "external"):
                raise ValueError("Invalid or ambiguous OPC relationship")
            seen.add(rid)
            external = mode == "external"
            resolved = None if external else _resolve(source, target)
            if resolved is not None and resolved not in part_bytes:
                raise ValueError("OPC relationship points to a missing part")
            relationships.append(Relationship(source, rid, row.get("Type", ""), target,
                                              external, resolved))
    relation_map = {(r.source, r.rel_id): r for r in relationships}
    placements = []
    relation_namespaces = {REL_ID_NS, STRICT_REL_ID_NS}
    for source, content in part_bytes.items():
        if not (source.endswith(".xml") and source not in ("[Content_Types].xml",)):
            continue
        try:
            root = _xml(content)
        except (ValueError, etree.XMLSyntaxError):
            continue
        for element in root.iter():
            for attribute, rid in element.attrib.items():
                qname = etree.QName(attribute)
                if qname.namespace not in relation_namespaces or qname.localname not in ("embed", "link", "id"):
                    continue
                relation = relation_map.get((source, rid))
                if relation is None:
                    continue
                geometry = []
                for node in element.iterancestors():
                    ancestor_name = etree.QName(node).localname
                    if ancestor_name == "spTree":
                        break
                    geometry.extend((etree.QName(child).localname, tuple(sorted(child.attrib.items())))
                                    for child in node.iter()
                                    if isinstance(child.tag, str) and
                                    etree.QName(child).localname in ("off", "ext", "from", "to", "xfrm", "srcRect"))
                    if ancestor_name in ("inline", "anchor", "oneCellAnchor", "twoCellAnchor"):
                        break
                geometry = list(dict.fromkeys(geometry))
                placements.append((source, rid, relation.resolved or relation.target, tuple(geometry)))
    return Inspection(sha256(raw).hexdigest(), records, tuple(relationships), tuple(placements))


def compare(before, after):
    """Return binary and package-level differences; unknown parts stay visible."""
    left, right = inspect(before), inspect(after)
    changes = []
    for name in sorted(left.parts.keys() | right.parts.keys()):
        a, b = left.parts.get(name), right.parts.get(name)
        if a is None or b is None:
            action = "Added" if a is None else "Removed"
            changes.append({"action": action, "part": name,
                            "kind": "image" if (a or b)["image"] else "embedded" if (a or b)["embedded"] else "resource",
                            "before": a, "after": b})
        elif a["sha256"] != b["sha256"]:
            changes.append({"action": "Modified", "part": name,
                            "kind": "image" if a["image"] or b["image"] else "embedded" if a["embedded"] or b["embedded"] else "xml" if a["xml"] is not None and b["xml"] is not None else "resource",
                            "before": a, "after": b,
                            "xml_semantically_equal": a["xml"] == b["xml"] if a["xml"] is not None and b["xml"] is not None else None})
    old_rels = {(r.source, r.rel_id): r for r in left.relationships}
    new_rels = {(r.source, r.rel_id): r for r in right.relationships}
    relationship_changes = []
    for key in sorted(old_rels.keys() | new_rels.keys(), key=str):
        a, b = old_rels.get(key), new_rels.get(key)
        if a != b:
            relationship_changes.append({"action": "Added" if a is None else "Removed" if b is None else "Modified",
                                         "source": key[0], "relationship_id": key[1],
                                         "before": a, "after": b})
    old_media = {n: p["sha256"] for n, p in left.parts.items() if p["image"]}
    new_media = {n: p["sha256"] for n, p in right.parts.items() if p["image"]}
    replaced = sorted(n for n in old_media.keys() & new_media.keys() if old_media[n] != new_media[n])
    removed = sorted(old_media.keys() - new_media.keys())
    added = sorted(new_media.keys() - old_media.keys())
    removed_by_hash, added_by_hash = {}, {}
    for name in removed:
        removed_by_hash.setdefault(old_media[name], []).append(name)
    for name in added:
        added_by_hash.setdefault(new_media[name], []).append(name)
    relocated = [{"sha256": digest, "before": old_names, "after": added_by_hash[digest]}
                 for digest, old_names in sorted(removed_by_hash.items()) if digest in added_by_hash]
    old_placements, new_placements = set(left.placements), set(right.placements)
    placement_changes = {"added": sorted(new_placements - old_placements, key=str),
                         "removed": sorted(old_placements - new_placements, key=str)}
    return {"binary_equal": left.binary_sha256 == right.binary_sha256,
            "before_sha256": left.binary_sha256, "after_sha256": right.binary_sha256,
            "parts": changes, "relationships": relationship_changes,
            "media": {"before": old_media, "after": new_media,
                      "added": added, "removed": removed, "replaced_parts": replaced,
                      "same_bytes_different_path": relocated,
                      "placement_changes": placement_changes}}
