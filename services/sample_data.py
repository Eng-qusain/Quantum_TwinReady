"""Generate FICTIONAL, reproducible sample datasets with deliberately injected defects.

Nothing here is Waha Oil Company data. Field names are public place names used only as
configurable sample locations; all TAGs, equipment and documents are invented.
"""
from __future__ import annotations

import random
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

SEED = 42
LABEL = "FICTIONAL SAMPLE DATA"

FIELDS = [("WAH", "Waha Field", "Oilfield", (28.50, 19.80)), ("SAM", "Samah Field", "Oilfield", (28.90, 19.10)),
          ("JAL", "Jalo Field", "Oilfield", (29.00, 21.50)), ("FAR", "Faregh Field", "Oilfield", (28.00, 19.00)),
          ("DAH", "Dahra Field", "Oilfield", (29.30, 17.90)), ("ESD", "Es Sider Terminal", "Terminal", (30.60, 18.30))]
TREE = {"Oilfield": {"Production Station": ["Production", "Utilities"], "Gathering Station": ["Gathering", "Separation"]},
        "Terminal": {"Export Terminal": ["Export", "Metering"], "Tank Farm": ["Storage", "Pumping"]}}
SYSTEMS = {"Production": "Crude Oil Production", "Utilities": "Power and Utilities", "Gathering": "Crude Oil Gathering",
           "Separation": "Oil Gas Separation", "Export": "Crude Export", "Metering": "Custody Metering",
           "Storage": "Crude Storage", "Pumping": "Transfer Pumping"}

EQUIP_TYPES = [("Pump", "P", "Transfer Pump"), ("Compressor", "K", "Gas Compressor"), ("Separator", "SEP", "Production Separator"),
               ("Heat Exchanger", "E", "Shell and Tube Exchanger"), ("Tank", "TK", "Storage Tank"), ("Motor", "M", "Electric Motor"),
               ("Generator", "G", "Diesel Generator"), ("Filter", "F", "Cartridge Filter"), ("Pressure Vessel", "VS", "Pressure Vessel")]
VALVE_TYPES = [("Gate", "V"), ("Globe", "V"), ("Ball", "V"), ("Butterfly", "V"), ("Check", "V"),
               ("Control", "CV"), ("Pressure-reducing", "PRV"), ("Safety / Relief", "PSV")]
INSTR_TYPES = [("Pressure Transmitter", "PT", "Pressure", "bar", 100), ("Temperature Transmitter", "TT", "Temperature", "degC", 200),
               ("Flow Transmitter", "FT", "Flow", "m3/h", 500), ("Level Transmitter", "LT", "Level", "%", 100),
               ("Pressure Indicator", "PI", "Pressure", "bar", 100), ("Temperature Indicator", "TI", "Temperature", "degC", 200),
               ("Control Valve", "FCV", "Flow Control", "%", 100), ("Switch", "PSH", "Pressure Protection", "bar", 100)]
CLASS_RATING = {150: 20.0, 300: 50.0, 600: 100.0, 900: 150.0}


def _locations() -> list[dict]:
    out = []
    for code, name, ftype, _ in FIELDS:
        for fac, areas in TREE[ftype].items():
            for area in areas:
                out.append({"field_code": code, "field": name, "field_type": ftype, "facility": fac, "area": area})
    return out


def generate(out_dir: Path | None = None, seed: int = SEED) -> dict[str, pd.DataFrame]:
    rng = random.Random(seed)
    locs = _locations()
    counters: dict[str, int] = {}

    def tag(prefix: str, start: int = 101) -> str:
        counters[prefix] = counters.get(prefix, start - 1) + 1
        return f"{prefix}-{counters[prefix]:03d}"

    def loc_key(l: dict) -> tuple:
        return (l["field"], l["facility"], l["area"])

    pid_no = {loc_key(l): f"DEMO-{l['field_code']}-PID-{i + 1:03d}" for i, l in enumerate(locs)}
    pid_by_field = {}
    for l in locs:
        pid_by_field.setdefault(l["field"], []).append(pid_no[loc_key(l)])

    # ---- equipment
    equipment = []
    for i in range(60):
        l = locs[i % len(locs)]
        etype, prefix, base = rng.choice(EQUIP_TYPES)
        t = tag(prefix)
        dp = rng.choice([10, 16, 25, 40, 63, 100]); dt = rng.choice([80, 100, 120, 150])
        equipment.append(dict(equipment_tag=t, equipment_name=f"{base} ({l['area']})", equipment_type=etype,
                              manufacturer=f"Fictional Mfg {rng.choice('ABCDE')}", model=f"M-{rng.randint(100, 999)}",
                              serial_number=f"SN-{rng.randint(100000, 999999)}", design_pressure=float(dp),
                              operating_pressure=round(dp * rng.uniform(0.4, 0.8), 1), pressure_unit="bar",
                              design_temperature=float(dt), operating_temperature=round(dt * rng.uniform(0.4, 0.8), 1),
                              temperature_unit="degC", equipment_status=rng.choice(["Operating", "Standby", "Out of Service", "Under Maintenance"]),
                              datasheet_reference=f"DEMO-DS-{t}", pid_reference=pid_no[loc_key(l)], model_3d_reference=None,
                              field=l["field"], facility=l["facility"], area=l["area"], _system=SYSTEMS[l["area"]]))

    # ---- pipelines
    pipelines = []
    eq_by_field: dict[str, list[str]] = {}
    for e in equipment:
        eq_by_field.setdefault(e["field"], []).append(e["equipment_tag"])
    for i in range(55):
        l = locs[i % len(locs)]
        mat = rng.choice(config_materials())
        dp = rng.choice({"RTP": [16, 20, 25], "Composite": [16, 25], "Other / Unknown": [10, 16]}.get(mat, [25, 40, 63, 100]))
        dt = {"RTP": 65, "Composite": 80}.get(mat, rng.choice([80, 100, 120]))
        pool = eq_by_field.get(l["field"]) or [e["equipment_tag"] for e in equipment]
        a, b = rng.sample(pool, 2) if len(pool) > 1 else (pool[0], pool[0])
        pipelines.append(dict(line_tag=tag("L"), from_equipment=a, to_equipment=b,
                              fluid_service=rng.choice(["Crude Oil", "Produced Water", "Gas", "Multiphase", "Injection Water"]),
                              nominal_diameter_in=float(rng.choice([2, 3, 4, 6, 8, 10, 12, 16, 20])), pipe_material=mat,
                              design_pressure=float(dp), operating_pressure=round(dp * rng.uniform(0.5, 0.85), 1), pressure_unit="bar",
                              design_temperature=float(dt), operating_temperature=round(dt * rng.uniform(0.4, 0.8), 1),
                              temperature_unit="degC", length_km=round(rng.uniform(0.2, 18), 2),
                              corrosion_allowance_mm=3.0 if mat == "Carbon Steel" else (0.0 if mat != "Other / Unknown" else None),
                              pid_reference=pid_no[loc_key(l)], line_list_reference=f"DEMO-{l['field_code']}-LL-001",
                              inspection_status=rng.choice(["Inspected", "Due", "Overdue", "Not Required"]),
                              field=l["field"], facility=l["facility"], area=l["area"], _system=SYSTEMS[l["area"]]))
    lines_by_field: dict[str, list[str]] = {}
    for p in pipelines:
        lines_by_field.setdefault(p["field"], []).append(p["line_tag"])

    # ---- wells (oilfields only)
    wells = []
    oil = [f for f in FIELDS if f[2] == "Oilfield"]
    wcount: dict[str, int] = {}
    for i in range(32):
        code, fname, _, (lat, lon) = oil[i % len(oil)]
        wcount[code] = wcount.get(code, 0) + 1
        wtype = rng.choice(["Oil Producer", "Gas Producer", "Water Injector"])
        wells.append(dict(well_tag=tag("WH", 1), well_name=f"{code}-{wcount[code]:02d}", well_type=wtype,
                          well_status=rng.choice(["Producing", "Shut-in", "Suspended", "Under Workover"]),
                          wellhead_equipment="Wellhead Assembly", completion_reference=f"DEMO-CMP-{i + 1:03d}",
                          service="Injection" if "Injector" in wtype else "Production",
                          associated_flowline=rng.choice(lines_by_field[fname]), associated_station="Production Station",
                          latitude=round(lat + rng.uniform(-0.15, 0.15), 5), longitude=round(lon + rng.uniform(-0.15, 0.15), 5),
                          field=fname, facility="Production Station", area="Production", _system="Crude Oil Production"))

    # ---- valves
    valves = []
    for i in range(45):
        l = locs[(i * 5) % len(locs)]
        vtype, prefix = rng.choice(VALVE_TYPES)
        cls = rng.choice(list(CLASS_RATING))
        valves.append(dict(valve_tag=tag(prefix), valve_type=vtype, nominal_diameter_in=float(rng.choice([2, 3, 4, 6, 8, 10, 12])),
                           pressure_class=cls, pressure_rating=CLASS_RATING[cls], pressure_unit="bar",
                           material=rng.choice(["Carbon Steel", "Stainless Steel", "Alloy Steel"]), manufacturer=f"Fictional Mfg {rng.choice('ABCDE')}",
                           service=rng.choice(["Crude Oil", "Produced Water", "Gas", "Multiphase"]),
                           associated_line_tag=rng.choice(lines_by_field.get(l["field"]) or [p["line_tag"] for p in pipelines]),
                           pid_reference=pid_no[loc_key(l)], datasheet_reference=None, operating_status=rng.choice(["Open", "Closed", "Throttled", "Locked Open"]),
                           field=l["field"], facility=l["facility"], area=l["area"], _system=SYSTEMS[l["area"]]))
    for v in valves:
        v["datasheet_reference"] = f"DEMO-DS-{v['valve_tag']}"

    # ---- instruments
    eq_by_loc: dict[tuple, list[str]] = {}
    for e in equipment:
        eq_by_loc.setdefault((e["field"], e["facility"], e["area"]), []).append(e["equipment_tag"])
    instruments = []
    for i in range(60):
        l = locs[(i * 7) % len(locs)]
        itype, prefix, svc, unit, rmax = rng.choice(INSTR_TYPES)
        t = tag(prefix)
        instruments.append(dict(instrument_tag=t, instrument_type=itype, measurement_service=svc, unit=unit, range_min=0.0,
                                range_max=float(rng.choice([rmax / 2, rmax, rmax * 2])) if unit != "%" else 100.0,
                                associated_equipment_tag=rng.choice(eq_by_loc.get(loc_key(l)) or [e["equipment_tag"] for e in equipment]),
                                associated_line_tag=rng.choice(lines_by_field.get(l["field"]) or [p["line_tag"] for p in pipelines]),
                                pid_reference=pid_no[loc_key(l)], datasheet_reference=f"DEMO-IDS-{t}",
                                instrument_status=rng.choice(["In Service", "Out of Service", "Calibration Due"]),
                                field=l["field"], facility=l["facility"], area=l["area"], _system=SYSTEMS[l["area"]]))

    # ---- documents
    docs: list[dict] = []

    def add_doc(number, title, dtype, disc, related, fname, fac=None, area=None):
        n = len(docs) + 1
        docs.append(dict(document_id=f"DOC-{n:04d}", document_number=number, document_title=title, document_type=dtype,
                         revision=rng.choice(["A", "B", "0", "1", "2"]), document_status=rng.choice(["IFC", "IFR", "As-Built", "Superseded"]),
                         discipline=disc, related_tag=related, issue_date=(date(2024, 1, 1) + timedelta(days=rng.randint(0, 900))).isoformat(),
                         source_file_name=f"{number}.pdf", field=fname, facility=fac, area=area))

    for l in locs:
        add_doc(pid_no[loc_key(l)], f"P&ID - {l['facility']} {l['area']}", "P&ID", "Process", None, l["field"], l["facility"], l["area"])
    for e in equipment:
        add_doc(e["datasheet_reference"], f"Datasheet {e['equipment_tag']}", "Equipment Datasheet", "Mechanical", e["equipment_tag"], e["field"], e["facility"], e["area"])
    for v in valves:
        add_doc(v["datasheet_reference"], f"Datasheet {v['valve_tag']}", "Equipment Datasheet", "Piping", v["valve_tag"], v["field"], v["facility"], v["area"])
    for i in instruments:
        add_doc(i["datasheet_reference"], f"Instrument datasheet {i['instrument_tag']}", "Equipment Datasheet", "Instrumentation", i["instrument_tag"], i["field"], i["facility"], i["area"])
    for code, fname, _, _ in FIELDS:
        add_doc(f"DEMO-{code}-LL-001", f"Line List - {fname}", "Line List", "Piping", None, fname)
        add_doc(f"DEMO-{code}-II-001", f"Instrument Index - {fname}", "Instrument Index", "Instrumentation", None, fname)
        add_doc(f"DEMO-{code}-EL-001", f"Equipment List - {fname}", "Equipment List", "Mechanical", None, fname)
        add_doc(f"DEMO-{code}-3D-001", f"3D Model Reference - {fname}", "3D Model Reference", "Plant Design", None, fname)
        add_doc(f"DEMO-{code}-SPEC-001", f"Piping Specification - {fname}", "Engineering Specification", "Piping", None, fname)

    # ---- model objects (about 88% of equipment/valves/instruments get one)
    mobjs: list[dict] = []
    for kind, rows, tkey, otype, disc in [("eq", equipment, "equipment_tag", "Equipment", "Mechanical"), ("vl", valves, "valve_tag", "Valve", "Piping"),
                                          ("in", instruments, "instrument_tag", "Instrument", "Instrumentation")]:
        for r in rows:
            if rng.random() < 0.88:
                n = len(mobjs) + 1
                mobjs.append(dict(model_object_id=f"M3D-{n:04d}", equipment_tag=r[tkey], object_name=f"OBJ_{r[tkey]}", object_type=otype,
                                  model_discipline=disc, associated_document=r["pid_reference"], model_status=rng.choice(["Validated", "Draft", "Under Review"]),
                                  last_validation_date=(date(2026, 1, 1) + timedelta(days=rng.randint(0, 300))).isoformat(),
                                  field=r["field"], facility=r["facility"]))
                if kind == "eq":
                    r["model_3d_reference"] = mobjs[-1]["model_object_id"]

    import copy
    snap = {"equipment": copy.deepcopy(equipment), "pipelines": copy.deepcopy(pipelines), "instruments": copy.deepcopy(instruments)}

    # ---- inject defects (recorded in the manifest so tests can prove detection)
    manifest: list[dict] = []

    expected = {"duplicate_tag": "TAG-002", "missing_description": "TAG-009", "missing_unit": "ATT-001", "invalid_pressure": "ATT-002",
                "incorrect_reference": "REF-001", "missing_document_link": "REF-002", "inconsistent_naming": "TAG-007",
                "unmatched_model_object": "TWN-002", "invalid_range": "ATT-003", "duplicate_model_id": "TWN-003"}

    def note(ds, key, dtype, detail, rule=None):
        manifest.append(dict(dataset=ds, record_key=key, defect_type=dtype, expected_rule=rule or expected[dtype], detail=detail))

    idx = list(range(len(equipment))); rng.shuffle(idx)
    pop = lambda n: [idx.pop() for _ in range(n)]
    for j in pop(3):  # duplicate TAGs
        src = equipment[(j + 1) % len(equipment)]["equipment_tag"]
        note("equipment", src, "duplicate_tag", f"{equipment[j]['equipment_tag']} replaced by duplicate of {src}")
        equipment[j]["equipment_tag"] = src
    for j in pop(5):
        equipment[j]["equipment_name"] = None; note("equipment", equipment[j]["equipment_tag"], "missing_description", "equipment_name blank")
    for j in pop(2):
        equipment[j]["pressure_unit"] = None; note("equipment", equipment[j]["equipment_tag"], "missing_unit", "pressure_unit blank")
    for j in pop(3):
        equipment[j]["operating_pressure"] = equipment[j]["design_pressure"] * 1.5
        note("equipment", equipment[j]["equipment_tag"], "invalid_pressure", "operating pressure exceeds design pressure")
    for j in pop(4):
        equipment[j]["pid_reference"] = "DEMO-XXX-PID-999"; note("equipment", equipment[j]["equipment_tag"], "incorrect_reference", "P&ID reference does not exist")
    for j in pop(5):
        equipment[j]["datasheet_reference"] = None; note("equipment", equipment[j]["equipment_tag"], "missing_document_link", "datasheet reference blank")
    variants = [(str.lower, "TAG-007", "lower case"), (lambda t: t.replace("-", ""), "TAG-007", "missing hyphen"),
                (lambda t: " " + t, "TAG-004", "leading space"), (lambda t: t.replace("-", "_"), "TAG-003", "underscore separator")]
    for j, (f, rule, what) in zip(pop(4), variants):
        old = equipment[j]["equipment_tag"]; equipment[j]["equipment_tag"] = f(old)
        note("equipment", equipment[j]["equipment_tag"], "inconsistent_naming", f"was {old} ({what})", rule)
    for j in rng.sample(range(len(pipelines)), 2):
        pipelines[j]["design_pressure"] = -abs(pipelines[j]["design_pressure"]); note("pipelines", pipelines[j]["line_tag"], "invalid_pressure", "negative design pressure")
    for j in rng.sample(range(len(valves)), 3):
        valves[j]["datasheet_reference"] = None; note("valves", valves[j]["valve_tag"], "missing_document_link", "datasheet reference blank")
    j = rng.randrange(len(valves)); valves[j]["pressure_rating"] = -1.0; note("valves", valves[j]["valve_tag"], "invalid_pressure", "negative pressure rating")
    j = rng.randrange(len(valves)); k = (j + 3) % len(valves)
    old = valves[j]["valve_tag"]; valves[j]["valve_tag"] = valves[k]["valve_tag"]; note("valves", valves[k]["valve_tag"], "duplicate_tag", f"{old} replaced by duplicate")
    for j in rng.sample(range(len(instruments)), 4):
        instruments[j]["unit"] = None; note("instruments", instruments[j]["instrument_tag"], "missing_unit", "unit blank")
    for j in rng.sample(range(len(instruments)), 3):
        instruments[j]["pid_reference"] = "DEMO-XXX-PID-998"; note("instruments", instruments[j]["instrument_tag"], "incorrect_reference", "P&ID reference does not exist")
    for j in rng.sample(range(len(instruments)), 2):
        instruments[j]["range_min"] = instruments[j]["range_max"] + 10; note("instruments", instruments[j]["instrument_tag"], "invalid_range", "range min above max")
    for n in range(5):
        mid = f"M3D-{len(mobjs) + 1:04d}"
        mobjs.append(dict(model_object_id=mid, equipment_tag=f"ZZ-{900 + n}", object_name=f"OBJ_ZZ-{900 + n}", object_type="Equipment",
                          model_discipline="Mechanical", associated_document=None, model_status="Draft", last_validation_date=None,
                          field=rng.choice(FIELDS)[1], facility=None))
        note("model_objects", f"ZZ-{900 + n}", "unmatched_model_object", f"model object {mid}: TAG ZZ-{900 + n} not in asset register")
    mobjs[-1]["model_object_id"] = mobjs[0]["model_object_id"]; note("model_objects", mobjs[0]["model_object_id"], "duplicate_model_id", "model id reused")

    # ---- Phase 5: Digital Twin readiness defects (separate random stream and manifest; the Phase 1-4 data above is unchanged by this)
    from collections import Counter
    rng3 = random.Random(seed + 2000)
    twin_manifest: list[dict] = []

    def tnote(tag, mid, defect, code, detail):
        twin_manifest.append(dict(record_key=tag, model_object_id=mid, defect_type=defect, expected_check=code, detail=detail))

    tag_count = Counter(str(r[k]) for rows, k in ((wells, "well_tag"), (pipelines, "line_tag"), (equipment, "equipment_tag"), (valves, "valve_tag"),
                                                   (instruments, "instrument_tag")) for r in rows)
    eq_by_tag = {r["equipment_tag"]: r for r in equipment}
    clean = [o for o in mobjs if tag_count.get(str(o["equipment_tag"])) == 1 and o["model_object_id"] != mobjs[0]["model_object_id"]
             and o["object_type"] in ("Equipment", "Valve", "Instrument") and not str(o["equipment_tag"]).startswith("ZZ-")]
    rng3.shuffle(clean)
    eq_pool = [o for o in clean if o["object_type"] == "Equipment" and o["equipment_tag"] in eq_by_tag]
    other_pool = [o for o in clean if o not in eq_pool]
    taken: set[str] = set()

    def draw(pool, n):
        got = [o for o in pool if o["model_object_id"] not in taken][:n]
        taken.update(o["model_object_id"] for o in got)
        return got
    other_type = {"Equipment": "Valve", "Valve": "Instrument", "Instrument": "Equipment"}
    for o in draw(other_pool, 3):                                   # object of the wrong type carries the TAG
        tnote(o["equipment_tag"], o["model_object_id"], "wrong_object_type", "RDY-B04", f"object type {o['object_type']} -> {other_type[o['object_type']]}")
        o["object_type"] = other_type[o["object_type"]]
    for o in draw(other_pool, 2):                                   # object recorded in another field / facility
        alt = next(l for l in locs if l["field"] != o["field"] and l["facility"] != o["facility"])   # both differ, so the reconciliation reports both
        tnote(o["equipment_tag"], o["model_object_id"], "wrong_location", "RDY-B05", f"location {o['field']} / {o['facility']} -> {alt['field']} / {alt['facility']}")
        o["field"], o["facility"] = alt["field"], alt["facility"]
    for o in draw(eq_pool, 2):                                      # equipment register points at a different model object
        other = next(x for x in mobjs if x["model_object_id"] != o["model_object_id"] and x["object_type"] == "Equipment" and not str(x["equipment_tag"]).startswith("ZZ-"))
        eq_by_tag[o["equipment_tag"]]["model_3d_reference"] = other["model_object_id"]
        tnote(o["equipment_tag"], o["model_object_id"], "conflicting_3d_reference", "RDY-B06", f"register points at {other['model_object_id']}")
    for o in draw(other_pool, 4):                                   # model object without a document link
        o["associated_document"] = None; tnote(o["equipment_tag"], o["model_object_id"], "missing_document_link", "RDY-W01", "associated document blank")
    for o in draw(other_pool, 3):                                   # document link to a document that does not exist
        o["associated_document"] = "DEMO-XXX-PID-997"; tnote(o["equipment_tag"], o["model_object_id"], "unknown_document_link", "RDY-W02", "document not in register")
    for o in draw(other_pool, 2):                                   # discipline differs
        o["model_discipline"] = "Electrical"; tnote(o["equipment_tag"], o["model_object_id"], "discipline_differs", "RDY-W07", "model discipline Electrical")
    for o in draw(eq_pool, 2):                                      # register lost its 3D reference
        eq_by_tag[o["equipment_tag"]]["model_3d_reference"] = None; tnote(o["equipment_tag"], o["model_object_id"], "register_missing_3d_reference", "RDY-W08", "equipment model_3d_reference blank")
    for o in draw(other_pool, 3):                                   # never validated
        o["last_validation_date"] = None; o["model_status"] = "Draft"; tnote(o["equipment_tag"], o["model_object_id"], "never_validated", "RDY-N01", "Draft, no validation date")

    # ---- asset register (mirrors the legacy domain registers, defects included)
    assets = []
    for kind, rows, tkey, nkey, disc in [("Well", wells, "well_tag", "well_name", "Wells"), ("Pipeline", pipelines, "line_tag", None, "Piping"),
                                         ("Equipment", equipment, "equipment_tag", "equipment_name", "Mechanical"),
                                         ("Valve", valves, "valve_tag", None, "Piping"), ("Instrument", instruments, "instrument_tag", None, "Instrumentation")]:
        for r in rows:
            name = r.get(nkey) if nkey else (f"Line {r[tkey]}" if kind == "Pipeline" else f"{r.get('valve_type') or r.get('instrument_type')} {r[tkey]}")
            assets.append(dict(asset_tag=r[tkey], asset_name=name, category=kind, system=r["_system"], discipline=disc,
                               status=r.get("equipment_status") or r.get("well_status") or r.get("operating_status") or r.get("instrument_status") or r.get("inspection_status"),
                               field=r["field"], facility=r["facility"], area=r["area"]))

    # ---- reference data "extracted from documents" (built from the CLEAN data, then given deliberate discrepancies)
    rng2 = random.Random(seed + 1000)          # separate stream: the register data above is unchanged by this
    rev = {d["document_number"]: d["revision"] for d in docs}
    ext: list[dict] = []
    rman: list[dict] = []

    def add_ext(source, docno, tag, rec, **kw):
        ext.append(dict(source_type=source, document_number=docno, document_revision=rev.get(docno), tag=tag, field=rec["field"], facility=rec["facility"],
                        area=rec["area"], **kw))
        return ext[-1]

    def rnote(comparison, key, etype, attr, detail, origin="injected source discrepancy"):
        rman.append(dict(comparison=comparison, record_key=key, expected_exception=etype, attribute=attr, origin=origin, detail=detail))

    for r in snap["equipment"]:
        pr = dict(design_pressure=r["design_pressure"], operating_pressure=r["operating_pressure"], pressure_unit=r["pressure_unit"],
                  design_temperature=r["design_temperature"], operating_temperature=r["operating_temperature"], temperature_unit=r["temperature_unit"])
        add_ext("Equipment Datasheet", r["datasheet_reference"], r["equipment_tag"], r, description=r["equipment_name"], item_class="Equipment",
                item_type=r["equipment_type"], pid_reference=r["pid_reference"], **pr)
        add_ext("P&ID Tag List", r["pid_reference"], r["equipment_tag"], r, description=r["equipment_name"], item_class="Equipment", item_type=r["equipment_type"])
    for r in snap["pipelines"]:
        add_ext("Line List", r["line_list_reference"], r["line_tag"], r, description=f"{r['fluid_service']} line", item_class="Line", item_type="Line",
                nominal_diameter_in=r["nominal_diameter_in"], pipe_material=r["pipe_material"], fluid_service=r["fluid_service"], from_item=r["from_equipment"],
                to_item=r["to_equipment"], design_pressure=r["design_pressure"], operating_pressure=r["operating_pressure"], pressure_unit=r["pressure_unit"],
                design_temperature=r["design_temperature"], operating_temperature=r["operating_temperature"], temperature_unit=r["temperature_unit"],
                pid_reference=r["pid_reference"])
    for r in snap["instruments"]:
        add_ext("P&ID Tag List", r["pid_reference"], r["instrument_tag"], r, description=f"{r['measurement_service']} {r['instrument_type']}", item_class="Instrument",
                item_type=r["instrument_type"])

    def counts(rows, key):
        c = {}
        for x in rows:
            c[x[key]] = c.get(x[key], 0) + 1
        return c
    eq_cnt, in_cnt = counts(equipment, "equipment_tag"), counts(instruments, "instrument_tag")
    ok_eq = [i for i, e in enumerate(equipment) if eq_cnt[e["equipment_tag"]] == 1 and e["equipment_tag"] == snap["equipment"][i]["equipment_tag"]
             and e["equipment_name"] and e["pressure_unit"] and e["datasheet_reference"] and e["pid_reference"] == snap["equipment"][i]["pid_reference"]
             and e["operating_pressure"] == snap["equipment"][i]["operating_pressure"]]
    ok_pl = [i for i, p in enumerate(pipelines) if p["design_pressure"] == snap["pipelines"][i]["design_pressure"]]
    ok_in = [i for i, x in enumerate(instruments) if in_cnt[x["instrument_tag"]] == 1 and x["instrument_tag"] == snap["instruments"][i]["instrument_tag"]
             and x["unit"] and x["pid_reference"] == snap["instruments"][i]["pid_reference"]]
    rng2.shuffle(ok_eq); rng2.shuffle(ok_pl); rng2.shuffle(ok_in)
    take = lambda pool, n: [pool.pop() for _ in range(n)]
    DS, LL = "Equipment Register vs Equipment Datasheets", "Pipeline Register vs Line List"
    PE, PI = "Equipment Register vs P&ID", "Instrument Index vs P&ID"

    def ds_row(tag):
        return next(x for x in ext if x["source_type"] == "Equipment Datasheet" and x["tag"] == tag)

    def pid_row(tag):
        return next(x for x in ext if x["source_type"] == "P&ID Tag List" and x["tag"] == tag)
    for i in take(ok_eq, 4):
        t = equipment[i]["equipment_tag"]; ds_row(t)["design_pressure"] = round(ds_row(t)["design_pressure"] * 1.5, 1); rnote(DS, t, "Conflicting pressure rating", "design_pressure", "datasheet pressure x1.5")
    for i in take(ok_eq, 3):
        t = equipment[i]["equipment_tag"]; ds_row(t)["pressure_unit"] = "psi"; rnote(DS, t, "Conflicting unit", "pressure_unit", "datasheet unit changed to psi")
    for i in take(ok_eq, 3):
        t = equipment[i]["equipment_tag"]; ds_row(t)["item_type"] = "Heat Exchanger" if equipment[i]["equipment_type"] != "Heat Exchanger" else "Pump"
        rnote(DS, t, "Different equipment type", "equipment_type", "datasheet type changed")
    for i in take(ok_eq, 3):
        t = equipment[i]["equipment_tag"]; ds_row(t)["description"] = "Replacement unit - see vendor note"; rnote(DS, t, "Conflicting description", "equipment_name", "datasheet description changed")
    for i in take(ok_eq, 2):
        t = equipment[i]["equipment_tag"]; ds_row(t)["design_temperature"] = ds_row(t)["design_temperature"] + 25; rnote(DS, t, "Conflicting temperature rating", "design_temperature", "datasheet temperature +25")
    for i in take(ok_eq, 3):
        t = equipment[i]["equipment_tag"]; ds_row(t)["document_revision"] = "X"; rnote(DS, t, "Incorrect revision reference", "document_revision", "datasheet cites revision X")
    for i in take(ok_pl, 3):
        t = pipelines[i]["line_tag"]; row = next(x for x in ext if x["source_type"] == "Line List" and x["tag"] == t)
        row["nominal_diameter_in"] = row["nominal_diameter_in"] + 2; rnote(LL, t, "Conflicting attribute", "nominal_diameter_in", "line list diameter +2 in")
    for i in take(ok_pl, 2):
        t = pipelines[i]["line_tag"]; row = next(x for x in ext if x["source_type"] == "Line List" and x["tag"] == t)
        row["pipe_material"] = "Stainless Steel" if row["pipe_material"] != "Stainless Steel" else "Carbon Steel"; rnote(LL, t, "Conflicting attribute", "pipe_material", "line list material changed")
    for i in take(ok_pl, 2):
        t = pipelines[i]["line_tag"]; row = next(x for x in ext if x["source_type"] == "Line List" and x["tag"] == t)
        row["design_pressure"] = row["design_pressure"] + 30; rnote(LL, t, "Conflicting pressure rating", "design_pressure", "line list pressure +30")
    for i in take(ok_eq, 4):   # register TAG missing from its P&ID tag list
        t = equipment[i]["equipment_tag"]; ext.remove(pid_row(t)); rnote(PE, t, "Unmatched TAG", "pid_reference", "TAG removed from P&ID tag list")
    for n, (tg, ty) in enumerate([("P-880", "Pump"), ("K-881", "Compressor"), ("TK-882", "Tank")]):   # TAG on a P&ID but not in the register
        base = ext[[x["source_type"] == "P&ID Tag List" and x["item_class"] == "Equipment" for x in ext].index(True) + n]
        ext.append(dict(source_type="P&ID Tag List", document_number=base["document_number"], document_revision=base["document_revision"], tag=tg,
                        description=f"{ty} (added on P&ID, not in register)", item_class="Equipment", item_type=ty, field=base["field"], facility=base["facility"], area=base["area"]))
        rnote(PE, tg, "Missing record", "tag", "TAG on P&ID but absent from register")
    for i in take(ok_in, 3):   # instrument missing from its P&ID tag list
        t = instruments[i]["instrument_tag"]; ext.remove(pid_row(t)); rnote(PI, t, "Unmatched TAG", "pid_reference", "TAG removed from P&ID tag list")
    for i in take(ok_in, 3):
        t = instruments[i]["instrument_tag"]; pid_row(t)["item_type"] = "Level Transmitter" if instruments[i]["instrument_type"] != "Level Transmitter" else "Flow Transmitter"
        rnote(PI, t, "Different equipment type", "instrument_type", "P&ID type changed")
    pids = sorted({x["document_number"] for x in ext if x["source_type"] == "P&ID Tag List"})
    for i in take(ok_in, 2):   # instrument drawn on a different P&ID than its register reference
        t = instruments[i]["instrument_tag"]; row = pid_row(t); row["document_number"] = next(p for p in pids if p != row["document_number"])
        row["document_revision"] = rev.get(row["document_number"]); rnote(PI, t, "Incorrect document reference", "pid_reference", "TAG listed on a different P&ID")
    base = next(x for x in ext if x["source_type"] == "P&ID Tag List" and x["item_class"] == "Instrument")
    for tg, ty in [("PT-890", "Pressure Transmitter"), ("TT-891", "Temperature Transmitter")]:
        ext.append(dict(source_type="P&ID Tag List", document_number=base["document_number"], document_revision=base["document_revision"], tag=tg,
                        description=f"{ty} (added on P&ID, not in register)", item_class="Instrument", item_type=ty, field=base["field"], facility=base["facility"], area=base["area"]))
        rnote(PI, tg, "Missing record", "tag", "TAG on P&ID but absent from instrument register")
    # consequences of the register defects above that the reconciliation must also find
    A3D, REG = "Asset Register vs 3D Model Objects", "Asset Register vs Detailed Registers"
    for d in manifest:
        k = d["record_key"]
        if d["defect_type"] == "unmatched_model_object":
            rnote(A3D, k, "Unmatched TAG", "equipment_tag", "3D object TAG not in asset register", "register defect")
        elif d["defect_type"] == "duplicate_tag" and d["dataset"] == "equipment":
            rnote(DS, k, "Duplicate TAG (ambiguous match)", "tag", "duplicated TAG in the register", "register defect")
            rnote(REG, k, "Duplicate TAG (ambiguous match)", "tag", "duplicated TAG in the register", "register defect")
        elif d["defect_type"] == "missing_description" and d["dataset"] == "equipment":
            rnote(DS, k, "Missing value", "equipment_name", "register description blank, datasheet has one", "register defect")
        elif d["defect_type"] == "inconsistent_naming" and "leading space" not in d["detail"]:   # whitespace-only differences belong to TAG-004, not reconciliation
            rnote(DS, k, "TAG spelling differs", "tag", d["detail"], "register defect")
        elif d["defect_type"] == "incorrect_reference" and d["dataset"] == "equipment":
            rnote(PE, k, "Incorrect document reference", "pid_reference", "register P&ID reference does not exist", "register defect")
        elif d["defect_type"] == "missing_document_link" and d["dataset"] == "equipment":
            rnote(DS, k, "Missing document reference", "datasheet_reference", "register has no datasheet link although a datasheet exists", "register defect")

    for d in twin_manifest:                                         # consequences of the Phase 5 defects that the reconciliation must also find
        k = d["record_key"]
        if d["defect_type"] == "wrong_object_type":
            rnote(A3D, k, "Different equipment type", "category", d["detail"], "register defect")
        elif d["defect_type"] == "wrong_location":
            rnote(A3D, k, "Conflicting location", "field", d["detail"], "register defect"); rnote(A3D, k, "Conflicting location", "facility", d["detail"], "register defect")
        elif d["defect_type"] == "conflicting_3d_reference":
            rnote(A3D, k, "Conflicting 3D reference", "model_3d_reference", d["detail"], "register defect")

    def frame(rows):
        df = pd.DataFrame(rows)
        df = df.drop(columns=[c for c in df.columns if c.startswith("_")])
        df.insert(len(df.columns), "data_label", LABEL)
        return df

    hierarchy = pd.DataFrame([{"field_code": l["field_code"], "field": l["field"], "field_type": l["field_type"],
                               "facility": l["facility"], "area": l["area"]} for l in locs])
    result = {"hierarchy": hierarchy, "assets": frame(assets), "wells": frame(wells), "pipelines": frame(pipelines), "equipment": frame(equipment),
              "valves": frame(valves), "instruments": frame(instruments), "documents": frame(docs), "model_objects": frame(mobjs),
              "doc_extracts": frame(ext), "defect_manifest": pd.DataFrame(manifest), "recon_manifest": pd.DataFrame(rman),
              "twin_manifest": pd.DataFrame(twin_manifest)}
    if out_dir is not None:
        out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
        for name, df in result.items():
            df.to_csv(out_dir / f"{name}.csv", index=False)
        write_legacy_samples(out_dir, result)
        (out_dir / "SAMPLE_DATA_NOTICE.txt").write_text(
            f"{LABEL}\nAll records are invented for demonstration. Not Waha Oil Company data.\n"
            "defect_manifest.csv lists the deliberately injected data-quality problems.\n")
    return result


def write_legacy_samples(out_dir: Path, data: dict[str, pd.DataFrame]) -> None:
    """Messy 'legacy' import files for demonstrating Phase 2 (different column names, delimiter, encoding, bad rows)."""
    eq = data["equipment"]
    clean = eq[eq["equipment_tag"].fillna("").str.match(r"^[A-Z]+-\d+$")].head(20).copy()
    clean["equipment_tag"] = clean["equipment_tag"].map(lambda t: f"{t.split('-')[0]}-{int(t.split('-')[1]) + 400:03d}")
    cols = {"equipment_tag": "TAG_NO", "equipment_name": "EQUIP_NAME", "equipment_type": "EQUIP_TYPE", "manufacturer": "MFR", "model": "MODEL_NO",
            "design_pressure": "DES_PRESS", "operating_pressure": "OP_PRESS", "pressure_unit": "P_UNIT", "pid_reference": "P_AND_ID",
            "datasheet_reference": "DS_REF", "field": "FIELD", "facility": "STATION", "area": "AREA"}
    leg = clean[list(cols)].rename(columns=cols).fillna("").astype(str)
    leg["P_UNIT"] = leg["P_UNIT"].replace({"bar": "BAR"})
    leg["REMARKS"] = "\u0645\u0644\u0627\u062d\u0638\u0627\u062a \u0645\u0646 \u0627\u0644\u0646\u0638\u0627\u0645 \u0627\u0644\u0642\u062f\u064a\u0645"  # Arabic: "notes from legacy system"
    extra = []
    extra.append({k: "" for k in leg.columns})                                              # blank row
    extra.append({**leg.iloc[1].to_dict(), "TAG_NO": "P-777", "OP_PRESS": "12 bar"})        # unparseable number -> rejected
    extra.append(dict(leg.iloc[2].to_dict()))                                               # exact duplicate -> rejected
    extra.append({**leg.iloc[3].to_dict(), "TAG_NO": ""})                                   # missing TAG -> warning
    extra.append({**leg.iloc[4].to_dict(), "TAG_NO": "K-778", "EQUIP_NAME": "N/A"})         # N/A description -> empty
    extra.append({**leg.iloc[5].to_dict(), "EQUIP_NAME": "=HYPERLINK(\"http://example.invalid\",\"x\")"})  # formula-like text -> inert + warning
    extra.append({**leg.iloc[6].to_dict(), "TAG_NO": " " + leg.iloc[7]["TAG_NO"]})          # whitespace + duplicate of another row -> warnings
    extra.append({**leg.iloc[8].to_dict(), "TAG_NO": eq["equipment_tag"].iloc[-1].strip(), "P_UNIT": "furlongs"})  # existing DB tag + bad unit
    leg = __import__("pandas").concat([leg, __import__("pandas").DataFrame(extra)], ignore_index=True)
    text = leg.to_csv(index=False, sep=";")
    (out_dir / "legacy_equipment_export.csv").write_bytes(text.encode("cp1256"))

    # datasheet data for the legacy equipment (import as 'Document Extracts', then reconcile): 3 deliberate conflicts + 1 TAG the register does not have
    from services import data_normalization as _dn
    keys = leg["TAG_NO"].map(_dn.normalize_tag_key)                      # TAGs that occur once in the final legacy file (extras included)
    once = set(keys[~keys.duplicated(keep=False) & keys.notna()])
    ds = clean[clean["equipment_tag"].map(_dn.normalize_tag_key).isin(once)].head(8).reset_index(drop=True)[["equipment_tag", "equipment_name", "equipment_type", "design_pressure", "pressure_unit", "design_temperature", "temperature_unit"]].copy()
    ds.columns = ["TAG_NO", "DESCRIPTION", "EQUIP_TYPE", "DES_PRESS", "P_UNIT", "DES_TEMP", "T_UNIT"]
    ds.insert(0, "REV", "A"); ds.insert(0, "DOC_NO", ds["TAG_NO"].map(lambda t: f"DEMO-DS-{t}")); ds.insert(0, "SOURCE", "Equipment Datasheet")
    ds.loc[ds.index[1], "DES_PRESS"] = ds.loc[ds.index[1], "DES_PRESS"] * 2          # pressure conflict
    ds.loc[ds.index[3], "P_UNIT"] = "psi"                                              # unit conflict
    ds.loc[ds.index[5], "EQUIP_TYPE"] = "Heat Exchanger" if ds.loc[ds.index[5], "EQUIP_TYPE"] != "Heat Exchanger" else "Pump"   # type conflict
    ds.loc[len(ds)] = ["Equipment Datasheet", "DEMO-DS-P-909", "A", "P-909", "Datasheet TAG not in the register", "Pump", 10.0, "bar", 80.0, "degC"]
    ds.to_csv(out_dir / "legacy_datasheet_extracts.csv", index=False)

    docs = data["documents"].head(15)[["document_number", "document_title", "document_type", "revision", "document_status", "discipline",
                                       "related_tag", "field", "issue_date", "source_file_name"]].copy()
    docs.columns = ["DOC_NO", "DOC_TITLE", "DOC_TYPE", "REV", "STATUS", "DISCIPLINE", "RELATED_TAG", "FIELD", "ISSUE_DT", "FILE"]
    docs["DOC_NO"] = docs["DOC_NO"].map(lambda x: x + "-LEG")
    docs["ISSUE_DT"] = docs["ISSUE_DT"].map(lambda d: "/".join(reversed(d.split("-"))))  # dd/mm/yyyy
    docs.loc[docs.index[3], "ISSUE_DT"] = "31/02/2025"  # impossible date -> rejected
    docs.fillna("").to_excel(out_dir / "legacy_documents.xlsx", index=False)


def config_materials() -> list[str]:
    import config
    return config.PIPE_MATERIALS


if __name__ == "__main__":
    import config
    out = generate(config.SAMPLE_DIR)
    print({k: len(v) for k, v in out.items()})
