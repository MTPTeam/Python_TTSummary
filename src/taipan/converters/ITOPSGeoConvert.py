from copy import deepcopy
from pathlib import Path
import sys

from lxml import etree as ET
from PyQt6.QtWidgets import QApplication
from taipan.gui.base import select_multi_rsl_files


INTERLOCKING_TYPES = {
    "atcBoard",
    "entry",
    "exit",
    "shunting",
    "etcsMarkerBoard",
}


def _local_name(element):
    return ET.QName(element).localname


def _find_direct(parent, name):
    for child in parent:
        if _local_name(child) == name:
            return child
    return None


def _convert_v14_stations(line_data):
    """Build the RailSys v11 <stations> structure from v14 temporal stations."""
    source_stations = _find_direct(line_data, "stations")
    target_stations = ET.Element("stations")

    if source_stations is None:
        return target_stations

    for source_station in source_stations:
        if _local_name(source_station) != "station":
            continue

        target_station = ET.SubElement(target_stations, "station")
        target_station.attrib.update(source_station.attrib)

        temporal = _find_direct(source_station, "temporalAttributes")
        initial = _find_direct(temporal, "initialValue") if temporal is not None else None

        if initial is None:
            # Defensive fallback if a station is already in the old layout.
            target_station.attrib.update(source_station.attrib)
            for child in source_station:
                target_station.append(deepcopy(child))
            continue

        # In v14 these station attributes moved under temporalAttributes/initialValue.
        target_station.attrib.update(initial.attrib)

        name_element = _find_direct(initial, "nameWithAlternative")
        if name_element is not None:
            target_station.set("name", name_element.get("name", ""))

        # v11 stores textElement directly under station. Ignore nameWithAlternative.
        for child in initial:
            if _local_name(child) != "nameWithAlternative":
                target_station.append(deepcopy(child))

    return target_stations


def convert_v14_to_v11(root):
    """Return a v11-style <line> root. Existing v11 input is returned unchanged."""
    if _local_name(root) == "line":
        return deepcopy(root)

    if _local_name(root) != "lineData":
        raise ValueError(
            f"Unsupported root element <{_local_name(root)}>. Expected <lineData> or <line>."
        )

    old_line_container = _find_direct(root, "oldLine")
    old_line = (
        _find_direct(old_line_container, "line")
        if old_line_container is not None
        else None
    )
    if old_line is None:
        raise ValueError("RailSys v14 file does not contain oldLine/line.")

    line = deepcopy(old_line)

    # Replace any embedded station collection with the v11 station structure.
    existing_stations = _find_direct(line, "stations")
    if existing_stations is not None:
        line.remove(existing_stations)

    stations = _convert_v14_stations(root)
    children = list(line)
    insert_at = next(
        (i for i, child in enumerate(children) if _local_name(child) == "nodes"),
        len(children),
    )
    line.insert(insert_at, stations)

    # RailSys v14 pluralised this block-section attribute.
    for blocksection in line.xpath('.//*[local-name()="blocksection"]'):
        if "signallingSystems" in blocksection.attrib:
            blocksection.set(
                "signallingSystem",
                blocksection.attrib.pop("signallingSystems"),
            )

    # v11 uses an empty dependentLinks element, not linkReferences.
    dependent_links = _find_direct(line, "dependentLinks")
    if dependent_links is not None:
        for child in list(dependent_links):
            dependent_links.remove(child)

    # Present in the v11 schema/sample but absent from the v14 oldLine section.
    if _find_direct(line, "switchGears") is None:
        switch_gears = ET.Element("switchGears")
        zug_fields = _find_direct(line, "zugNummernFelder")
        if zug_fields is not None:
            line.insert(line.index(zug_fields) + 1, switch_gears)
        else:
            line.append(switch_gears)

    return line


def apply_itops_geo_convert(line):
    """Retain the original ITOPS GeoConvert behaviour."""
    for element in line.iter():
        if element.get("type") in INTERLOCKING_TYPES:
            element.set("interlockingMachine", "Base2016")


def _write_xml(path, root):
    xml = ET.tostring(
        root,
        pretty_print=True,
        encoding="UTF-8",
        xml_declaration=False,
    )
    header = b'<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n'
    Path(path).write_bytes(header + xml)


def process_file(path):
    parser = ET.XMLParser(remove_blank_text=True, huge_tree=True)
    tree = ET.parse(str(path), parser)
    line = convert_v14_to_v11(tree.getroot())
    apply_itops_geo_convert(line)
    _write_xml(path, line)
    return path


def run_geo_convert(paths=None):
    """Select and convert RSL files in place, matching the existing workflow."""
    if not paths:
        paths = select_multi_rsl_files()
    if not paths:
        return []

    processed = []
    errors = []

    for item in paths:
        path = Path(item)
        if path.suffix.lower() not in {".rsl", ".xml"}:
            continue
        try:
            process_file(path)
            processed.append(str(path))
        except Exception as exc:
            errors.append(f"{path}: {exc}")

    if errors:
        raise RuntimeError("Some files could not be converted:\n" + "\n".join(errors))

    return processed


if __name__ == "__main__":
    app = QApplication.instance() or QApplication(sys.argv)
    selected_paths = select_multi_rsl_files()
    if selected_paths:
        run_geo_convert(selected_paths)
