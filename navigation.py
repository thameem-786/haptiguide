"""
HaptiGuide AI — Backend A* Pathfinding, Dynamic Rerouting & Direction Engine.

Uses the 384x256 occupancy grid (1 cell = 4 px) derived from static/floorplan.png.
Implements:
  - 4-direction A* with Manhattan distance heuristic: F(n) = G(n) + H(n)
  - Special stairs zones with configurable cost and explicit stairs warnings
  - Dynamic obstacle grid with confirmation filtering, cooldowns & TTL expiry
  - Relative-angle direction calculation (heading-aware + route preview fallback)
"""

import base64
import heapq
import json
import math
import os
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

CELL = 4
GW = 384
GH = 256
START_PX: Tuple[float, float] = (420.0, 640.0)
PX_PER_METER = 36.0
WALK_SPEED_MPS = 0.8

# Stairs bounding boxes in pixel coordinates (1536x1024)
STAIRS_ZONES = [
    {"id": "stairs1", "name": "Staircase (ST-1)", "x1": 60, "y1": 45, "x2": 215, "y2": 220},
    {"id": "stairs2", "name": "Staircase (ST-2)", "x1": 60, "y1": 668, "x2": 215, "y2": 838},
]

DESTINATIONS: Dict[str, Dict] = {
    "e201":    {"name": "Communication Lab (E201)", "pt": (387, 150)},
    "e202":    {"name": "VLSI Lab (E202)",          "pt": (717, 150)},
    "e203":    {"name": "Embedded Lab (E203)",      "pt": (1085, 150)},
    "male":    {"name": "Restroom (Male)",          "pt": (1385, 165)},
    "e204":    {"name": "Electronics Lab (E204)",   "pt": (1357, 395)},
    "e205":    {"name": "Faculty Room (E205)",      "pt": (190, 390)},
    "lift":    {"name": "Lift",                     "pt": (250, 525)},
    "stairs1": {"name": "Staircase (ST-1)",         "pt": (135, 110), "is_stairs": True},
    "stairs2": {"name": "Staircase (ST-2)",         "pt": (135, 760), "is_stairs": True},
    "e206":    {"name": "Classroom (E206)",         "pt": (430, 760)},
    "e207":    {"name": "Project Lab (E207)",       "pt": (810, 760)},
    "e208":    {"name": "Seminar Hall (E208)",      "pt": (1230, 760)},
    "female":  {"name": "Restroom (Female)",        "pt": (1385, 560)},
    "open":    {"name": "Open Area",                "pt": (766, 460)},
}

GRID_B64 = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAP//gAAAAAH///AAAAAAAH///AAAAAAAAAD//8AAAAH///+AAAAAAA/+AAAAAAAAAP//gAAAAAH///AAAAAAAH///AAAAAAAAAB//8AAAAH///+AAAAAAA/+AAAAAAAAAP//gAAAAAH///AAAAAAAH///AAAAAAAAAA//8AAAAH///+AAAAAAA/+AAAAAAAAAf//wAAAAAH///AAAAAAAH///AAAAAAAAAA//8AAAAH////AAAAAAB/+AAAAAAAAAf//wAAAAAP///gAAAAAAP///gAAAAAAAAA//+AAAAP////AAAAAAB//AAAAAAAB/////8Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////4Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////4Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////8Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////8Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////8Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////8Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////4Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////8Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////4Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////4Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////4Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////4Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////4Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////4Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////4Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////4Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////4Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////4Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////8Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////8Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////8Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////8Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////8Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////8Af//////////8Af////////////8A//////////////4AP//////gAAAAB/////8Af//////////8Af////////////8A//////////////4Af//////gAAAAB/////8Af//////////8Af////////////8A//////////////4Af//////gAAAAB/////8Af//////////8Af////////////8A//////////////4A///////gAAAAB/////8Af//////////8Af////////////8A//////////////4A///////gAAAAB/////8Af//////////8Af////////////8A//////////////4A///////gAAAAB/////8Af//////////8Af////////////8A//////////////4A///////gAAAAH/////8Af//////////8Af////////////8A//////////////4Af//////wAAAA//////8Af//////////8Af////////////8A//////////////4AP///////AAAA//////8Af//////////8Af////////////8A//////////////4AP///////AAAA//////8Af//////////8Af////////////8A//////////////4AP///////AAAA//////8Af//////////8Af////////////8A//////////////4AP///////AAAA//////8Af//////////8Af////////////8A//////////////4AP///////AAAA//////8Af//////////8Af////////////8A//////////////4AP///////AAAA//////8Af//////////8Af////////////8A//////////////4AP///////AAAA//////8Af//////////8Af////////////8A//////////////4AP///////AAAA//////8AAP/gAAAAAAf8AD/gAAAAAAAAA/4AP+AAAAAAAAAAAAAAP///////AAAA//////8AAD+AAAAAAAP4AB/AAAAAAAAAAfwAH8AAAAAAAAAAAAAAP//////gAAAAD/////4AAD+AAAAAAAP4AB/AAAAAAAAAAfgAH8AAAAAAAAAAAAAAP8AAAAAAAAAAB/////4AAB+AAAAAAAP4AB/AAAAAAAAAAfgAH8AAAAAAAAAAAAAAPwAAAAAAAAAAB/////4AAB+AAAAAAAP4AB/AAAAAAAAAAfgAH8AAAAAAAAAAAAAAPwAAAAAAAAAAB/////4AAB+AAAAAAAP4AB/AAAAAAAAAAfgAH8AAAAAAAAAAAAAAPwAAAAAAAAAAB/////8AAD+AAAAAAAP4AB/AAAAAAAAAAfwAH8AAAAAAAAAAAAAAfwAAAAAAAAAAB/////8AAD+AAAAAAAP4AB/AAAAAAAAAAfwAH8AAAAAAAAAAAAAAfwAAAAAAAAAAB//////AAP/gAAAAAA/+AH/wAAAAAAAAB/8Af/AAAAAAAAAAAAAB/wAAAAAAAAAAB//////////////////////////////////////////////4B////4AAAAAAAAAAB//////////////////////////////////////////////8D//////////gAAAAB//////////////////////////////////////////////////////////gAAAAB//////////////////////////////////////////////////////////gAAAAB//////////////////////////////////////////////////////////gAAAAB//////////////////////////////////////////////////////////gAAAAB//////////////////////////////////////////////////////////gAAAAB//////////////////////////////////////////////////////////gAAAAB//////////////////////////////////////////////+D//////////gAAAAB//////////////8H//////////////////////////gP//8B//////////gAAAAAAAAAAAAAAAAf//wB//////////////////////////AH//4AAAAAAAAAAAAAAAAAAAAAAAAAAAAf//wB//////////////////////////AD//4AAAAAAAAAAAAAAAAAAAAAAAAAAAAP//gA//////////////////////////AD//4AAAAAAAAAAAAAAAAAAAAAAAAAAAAP//gA//////////////////////////AD//4AAAAAAAAAAAAAAAAAAAAAAAAAAAAP//gB4AAAAAAAAAAAP4AAAAAAAAAAAHAD//4AAAAAAAAAAAAAAAAAAAAAAAAAAAAP//gBwAAAAAAAAAAAHwAAAAAAAAAAAHAD//4AAAAAAAAAAAAAAAAAAAAAAAAAAAAP//gAwAAAAAAAAAAAHwAAAAAAAAAAADAD//4AAAAAAAAAAAAAAAAAAAAAAAAAAAAf//wBwAAAAAAAAAAAHwAAAAAAAAAAADAH//4AAAAAAAAAAAAAAAAD//////////Af//wBwAAAAAAAAAAAHwAAAAAAAAAAADAH//4B//////////gAAAA/////////////////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B//////////5AAAA/////////////////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B///////////AAAA/////////////////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B///////////AAAA/////////////////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B///////////AAAA/////////////////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B///////////AAAA/////////////////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B///////////AAAA///////////x/////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B///////////AAAA///////////Af////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B///////////AAAA///////////Af////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B///////////AAAA//////////+AP////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B///////////AAAA//////////+AP////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B///////////AAAA//////////+AP////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B///////////AAAA//////////+AP////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B///////////AAAA//////////+AP////wAAAAAAAAAAAPwAAAAAAAAAAAD////4B///////////AAAA//////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////4B///////////AAAA//////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////4B///////////AAAA//////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////4B///////////AAAA//////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////4B///////////AAAAD/////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////4B//////////wAAAAB/////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////4B//////////gAAAAB/////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////4B//////////gAAAAB/////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////4B//////////gAAAAB/////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////4B//////////gAAAAB/////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////4B//////////gAAAAB/////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////8B//////////gAAAAB/////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////////////////gAAAAB/////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////////////////gAAAAB/////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////////////////gAAAAB/////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////////////////gAAAAB/////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////////////////gAAAAB/////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////////////////gAAAAB/////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////////////////gAAAAB/////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////8B//////////gAAAAB/////////+AP////wAAAAAAAAB/////8AAAAAAAAAD////4B//////////gAAAAAAAAAAAAAAAAP////wAAAAAAAAB/////8AAAAAAAAAD////4AAAAAAAAAAAAAAAAAAAAAAAAAAAAP////wAAAAAAAAB/////8AAAAAAAAAD////4AAAAAAAAAAAAAAAAAAAAAAAAAAAAP////wAAAAAAAAB/////8AAAAAAAAAD////4AAAAAAAAAAAAAAAAAAAAAAAAAAAAP////wAAAAAAAAB/////8AAAAAAAAAD////4AAAAAAAAAAAAAAAAAAAAAAAAAAAAP////wAAAAAAAAB/////8AAAAAAAAAD////4AAAAAAAAAAAAAAAAAAAAAAAAAAAAP////wAAAAAAAAB/////8AAAAAAAAAD////4AAAAAAAAAAAAAAAAAAAAAAAAAAAAP////wAAAAAAAAB/////8AAAAAAAAAD////4AAAAAAAAAAAAAAAAAAAAAAAAAAAAf////wAAAAAAAAB/////8AAAAAAAAAD////4AAAAAAAAAAAAAAAAAAAAAAAAAAAAf////wAAAAAAAAB/////8AAAAAAAAAD////4B/+AP//////gAAAAB///wB/////x/////wAAAAAAAAB/////8AAAAAAAAAD////4B/+AP//////gAAAAB///wB///////////wAAAAAAAAB/////8AAAAAAAAAD////4B/+AP//////gAAAAB///wB///////////wAAAAAAAAB/////8AAAAAAAAAD////4B/+AP//////gAAAAB///wB///////////wAAAAAAAAB/////8AAAAAAAAAD////4B/+AP//////gAAAAB///wB///////////wAAAAAAAAB/////8AAAAAAAAAD////4B/+AP//////gAAAAB///wB///////////wAAAAAAAAB/////8AAAAAAAAAD////4B/+AP//////gAAAAB///wB///////////wAAAAAAAAB/////8AAAAAAAAAD////4B/+AP//////gAAAAD///wB/////gf////wAAAAAAAAB/////8AAAAAAAAAD////4B/+AP//////gAAAA////wB/////Af////wAAAAAAAAB/////8AAAAAAAAAD////4B/+AP//////gAAAA////wB/////AP////wAAAAAAAAB/////8AAAAAAAAAD////4B/+AP//////5AAAA////wB/////AP////wAAAAAAAAAAAP4AAAAAAAAAAAD////4B/+AP///////AAAA////wB/////AP////wAAAAAAAAAAAHwAAAAAAAAAAAD////8D//Af///////AAAA////wAAAAAAAP////wAAAAAAAAAAAHwAAAAAAAAAAAD////////Af///////AAAA////wAAAAAAAP////wAAAAAAAAAAAHwAAAAAAAAAAAD/////////////////AAAA////wAAAAAAAP////wAAAAAAAAAAAHwAAAAAAAAAAAD/////////////////AAAA////wAAAAAAAP////wAAAAAAAAAAAHwAAAAAAAAAAAD////+P///////////AAAA////wAAAAAAAP////wAAAAAAAAAAAHwAAAAAAAAAAAD////8D///////////AAAA////wAAAAAAAP////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B///////////AAAA////4AAAAAAAP////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B//x////////AAAA////4AAAAAAAf////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B//Af///////AAAA///////////gf////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B//Af///////AAAAD////////////////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B/+AP///////AAAAB////////////////wAAAAAAAAAAAHwAAAAAAAAAAAD////4B/+AP//////wAAAAB////////////////wAAAAAAAAAAAHwAAAAAAAAAAAD////4AAAAP//////gAAAAB////////////////wAAAAAAAAAAAHwAAAAAAAAAAAD////4AAAAP//////gAAAAB//////////////4DwAAAAAAAAAAAHwAAAAAAAAAAADgP//4AAAAP//////gAAAAB//////////////wBwAAAAAAAAAAAHwAAAAAAAAAAADAH//4AAAAP//////gAAAAB//////////gf//gBwAAAAAAAAAAAHwAAAAAAAAAAADAD//4AAAAP//////gAAAAB//////////Af//gAwAAAAAAAAAAAHwAAAAAAAAAAAHAD//4AAAAP//////gAAAAB//////////AP//gA4AAAAAAAAAAAP4AAAAAAAAAAAPAD//4AAAAP//////gAAAAB//////////AP//gA//////////////////////////AD//8AAAAP//////gAAAAB//////////AP//gA//////////////////////////AD/////+AP//////gAAAAB//////////AP//gB//////////////////////////AD/////+AP//////gAAAAB//////////AP//wB//////////////////////////AH/////+AP//////gAAAAB//////////AP//wD//////////////////////////AH/////+AP//////gAAAAB//////////AP/////////////////////////////////////+AP//////gAAAAB//////////AP/////////////////////////////////////+AP//////gAAAAB//////////AP/////////////////////////////////////+AP//////gAAAAB//////////AP/////////////////////////////////////+AP//////gAAAAB//////////AP/////////////////////////////////////+AP//////gAAAAB/////+AAAAAP/////////////////////////////////////+AP//////gAAAAB/////8AAAAAA/4AAAAAAAAAB/gAAAAAAAAAAAAAH/AAAAAAAf4AAAAAAAAAAAAAB/////8AAAAAAfwAAAAAAAAAB/gAAAAAAAAAAAAAD+AAAAAAAP4AAAAAAAAAAAAAB/////8AAAAAAfwAAAAAAAAAA/AAAAAAAAAAAAAAD+AAAAAAAPwAAAAAAAAAAAAAB/////8AAAAAAfwAAAAAAAAAA/AAAAAAAAAAAAAAD+AAAAAAAPwAAAAAAAAAAAAAB/////8AAAAAAfwAAAAAAAAAA/AAAAAAAAAAAAAAD8AAAAAAAPwAAAAAAAAAAAAAB/////8AAAAAAfwAAAAAAAAAA/AAAAAAAAAAAAAAD8AAAAAAAPwAAAAAAAAAAAAAB/////8AAAAAAfwAAAAAAAAAB/AAAAAAAAAAAAAAD+AAAAAAAP4AAAAAAAAAAAAAD/////8AAAAAAf4AAAAAAAAAB/gAAAAAAAAAAAAAH+AAAAAAAP4AAAAAAAAAAAAA//////8Af//////////////AP/////////////8Af///////////////////AAAA//////8Af//////////////AP/////////////8Af///////////////////AAAA//////8Af//////////////AP/////////////8Af///////////////////AAAA//////8Af//////////////AP/////////////8Af///////////////////AAAA//////8Af//////////////AP/////////////8Af///////////////////AAAA//////8Af//////////////AP/////////////8Af///////////////////AAAA//////8Af//////////////AP/////////////8Af///////////////////AAAA//////8Af//////////////AP/////////////8Af///////////////////AAAA//////8Af//////////////AP/////////////8Af///////////////////AAAA//////8Af//////////////AP/////////////8Af///////////////////AAAA//////8Af//////////////AP/////////////8Af///////////////////AAAA//////8Af//////////////AP/////////////8Af///////////////////AAAA//////8Af//////////////AP/////////////8Af///////////////////AAAA//////8Af//////////////AP/////////////8Af///////////////////AAAAD/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAB/////8Af//////////////AP/////////////8Af//////////////////gAAAAAAP//4AAAAAAP///4AAAAAAAAf//8AAAAAD///AAAAAP///gAAAAf///gAAAAAAAAAP//4AAAAAAP///wAAAAAAAAf//4AAAAAD///AAAAAP///AAAAAP///gAAAAAAAAAP//4AAAAAAP///wAAAAAAAAf//4AAAAAD///AAAAAP///AAAAAP///AAAAAAAAAAP//4AAAAAAP///wAAAAAAAAf//4AAAAAD///AAAAAP///AAAAAP///AAAAAAAAAAP//4AAAAAAP///wAAAAAAAAf//4AAAAAD///AAAAAP///AAAAAP///AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"


def _decode_grid(b64_str: str) -> bytearray:
    padded = b64_str + "=" * (-len(b64_str) % 4)
    raw = base64.b64decode(padded)
    total = GW * GH
    cells = bytearray(total)
    for i in range(total):
        cells[i] = (raw[i >> 3] >> (7 - (i & 7))) & 1
    return cells


BASE_GRID = _decode_grid(GRID_B64)

FLOOR2_RECTS = [
    {"key": "e201",    "x": 235,  "y": 45,  "w": 295, "h": 177},
    {"key": "e202",    "x": 545,  "y": 45,  "w": 345, "h": 177},
    {"key": "e203",    "x": 905,  "y": 45,  "w": 365, "h": 177},
    {"key": "male",    "x": 1295, "y": 45,  "w": 180, "h": 185},
    {"key": "e204",    "x": 1213, "y": 312, "w": 262, "h": 156},
    {"key": "e205",    "x": 60,   "y": 312, "w": 260, "h": 158},
    {"key": "lift",    "x": 180,  "y": 488, "w": 140, "h": 67},
    {"key": "stairs1", "x": 60,   "y": 45,  "w": 155, "h": 175},
    {"key": "stairs2", "x": 60,   "y": 668, "w": 155, "h": 170},
    {"key": "e206",    "x": 235,  "y": 685, "w": 373, "h": 153},
    {"key": "e207",    "x": 625,  "y": 685, "w": 362, "h": 153},
    {"key": "e208",    "x": 1003, "y": 685, "w": 472, "h": 153},
    {"key": "female",  "x": 1295, "y": 485, "w": 180, "h": 183},
    {"key": "open",    "x": 685,  "y": 373, "w": 157, "h": 172},
]

FLOORS: Dict[str, Dict] = {
    "Floor 2": {
        "image": "/static/floorplan.png",
        "start": list(START_PX),
        "grid": BASE_GRID,
        "destinations": DESTINATIONS,
        "stairs": STAIRS_ZONES,
        "rects": FLOOR2_RECTS,
    }
}

_floors_json_path = os.path.join(os.path.dirname(__file__), "floors_data.json")
if os.path.exists(_floors_json_path):
    with open(_floors_json_path, "r", encoding="utf-8") as _f:
        _extra = json.load(_f)
    for _fname, _fdata in _extra.items():
        FLOORS[_fname] = {
            "image": "/static/" + os.path.basename(_fdata["image"]),
            "start": _fdata["start"],
            "grid": _decode_grid(_fdata["grid_b64"]),
            "destinations": {
                k: {"name": v["name"], "pt": tuple(v["pt"]), "is_stairs": v.get("is_stairs", False)}
                for k, v in _fdata["destinations"].items()
            },
            "stairs": _fdata["stairs"],
            "rects": _fdata["rects"],
        }


def get_floors_metadata() -> Dict[str, Dict]:
    return {
        fname: {
            "image": f["image"],
            "start": f["start"],
            "destinations": {k: v["name"] for k, v in f["destinations"].items()},
            "rects": f["rects"],
        }
        for fname, f in FLOORS.items()
    }


def px_to_cell(pt: Tuple[float, float]) -> Tuple[int, int]:
    cx = int(math.floor(pt[0] / CELL))
    cy = int(math.floor(pt[1] / CELL))
    return cx, cy


def cell_to_px(cell: Tuple[int, int]) -> Tuple[float, float]:
    return (cell[0] * CELL + CELL / 2.0, cell[1] * CELL + CELL / 2.0)


def in_bounds(cx: int, cy: int) -> bool:
    return 0 <= cx < GW and 0 <= cy < GH


def is_stairs_px(px: Tuple[float, float]) -> Optional[Dict]:
    x, y = px
    for z in STAIRS_ZONES:
        if z["x1"] <= x <= z["x2"] and z["y1"] <= y <= z["y2"]:
            return z
    return None


def is_stairs_cell(cx: int, cy: int) -> bool:
    return is_stairs_px(cell_to_px((cx, cy))) is not None


@dataclass
class DynamicObstacle:
    id: str
    x: float
    y: float
    radius_px: float
    created_at: float
    expires_at: float
    source: str = "sensor"
    distance_cm: Optional[float] = None


@dataclass
class NavigationConfig:
    normal_cost: float = 1.0
    stairs_cost: float = 3.5
    wall_near_cost: float = 1.35
    obstacle_ttl_s: float = 30.0
    reroute_cooldown_s: float = 3.0
    obstacle_confirm_count: int = 2
    obstacle_threshold_cm: float = 100.0


class NavigationEngine:
    """Thread-safe (when guarded by caller lock) A* & dynamic rerouting engine."""

    def __init__(self, config: Optional[NavigationConfig] = None):
        self.config = config or NavigationConfig()
        self.obstacles: List[DynamicObstacle] = []
        self._obstacle_seq = 0
        self._sensor_confirm_streak = 0
        self._last_reroute_ts = 0.0

    def purge_expired_obstacles(self, now: Optional[float] = None) -> bool:
        now = now or time.time()
        before = len(self.obstacles)
        self.obstacles = [o for o in self.obstacles if o.expires_at > now]
        return len(self.obstacles) != before

    def clear_obstacles(self) -> None:
        self.obstacles.clear()
        self._sensor_confirm_streak = 0

    def add_obstacle(
        self,
        x_px: float,
        y_px: float,
        radius_px: float = 28.0,
        ttl_s: Optional[float] = None,
        source: str = "manual",
        distance_cm: Optional[float] = None,
    ) -> DynamicObstacle:
        now = time.time()
        self.purge_expired_obstacles(now)
        self._obstacle_seq += 1
        ttl = ttl_s if ttl_s is not None else self.config.obstacle_ttl_s
        obs = DynamicObstacle(
            id=f"obs-{self._obstacle_seq}",
            x=float(x_px),
            y=float(y_px),
            radius_px=float(radius_px),
            created_at=now,
            expires_at=now + ttl,
            source=source,
            distance_cm=distance_cm,
        )
        # Merge if very close to an existing obstacle from the same source
        for existing in self.obstacles:
            if math.hypot(existing.x - obs.x, existing.y - obs.y) < 20.0:
                existing.expires_at = obs.expires_at
                existing.distance_cm = obs.distance_cm
                return existing
        self.obstacles.append(obs)
        return obs

    def _blocked_cell_set(self) -> set:
        self.purge_expired_obstacles()
        blocked = set()
        for obs in self.obstacles:
            r_cells = max(1, int(math.ceil(obs.radius_px / CELL)))
            ocx, ocy = px_to_cell((obs.x, obs.y))
            for dy in range(-r_cells, r_cells + 1):
                for dx in range(-r_cells, r_cells + 1):
                    nx, ny = ocx + dx, ocy + dy
                    if in_bounds(nx, ny) and (dx * dx + dy * dy) * (CELL * CELL) <= obs.radius_px * obs.radius_px:
                        blocked.add((nx, ny))
        return blocked

    def is_cell_walkable(self, cx: int, cy: int, blocked_cells: Optional[set] = None, grid_bytes: Optional[bytearray] = None) -> bool:
        if not in_bounds(cx, cy):
            return False
        g = grid_bytes if grid_bytes is not None else BASE_GRID
        if g[cy * GW + cx] != 1:
            return False
        if blocked_cells and (cx, cy) in blocked_cells:
            return False
        return True

    def snap_to_walkable(self, pt: Tuple[float, float], blocked_cells: Optional[set] = None, max_radius_cells: int = 12, grid_bytes: Optional[bytearray] = None) -> Optional[Tuple[int, int]]:
        cx, cy = px_to_cell(pt)
        if not in_bounds(cx, cy):
            return None
        if self.is_cell_walkable(cx, cy, blocked_cells, grid_bytes):
            return (cx, cy)
        seen = {(cx, cy)}
        q = deque([(cx, cy, 0)])
        while q:
            x, y, d = q.popleft()
            if d >= max_radius_cells:
                continue
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = x + dx, y + dy
                if not in_bounds(nx, ny) or (nx, ny) in seen:
                    continue
                if self.is_cell_walkable(nx, ny, blocked_cells, grid_bytes):
                    return (nx, ny)
                seen.add((nx, ny))
                q.append((nx, ny, d + 1))
        return None

    def _cell_cost(self, cx: int, cy: int, grid_bytes: Optional[bytearray] = None, stairs_zones: Optional[List[Dict]] = None) -> float:
        px = cell_to_px((cx, cy))
        sz = stairs_zones if stairs_zones is not None else STAIRS_ZONES
        for z in sz:
            if z["x1"] <= px[0] <= z["x2"] and z["y1"] <= px[1] <= z["y2"]:
                return self.config.stairs_cost
        g = grid_bytes if grid_bytes is not None else BASE_GRID
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = cx + dx, cy + dy
            if not in_bounds(nx, ny) or g[ny * GW + nx] == 0:
                return self.config.wall_near_cost
        return self.config.normal_cost

    def compute_astar_route(
        self,
        destination_key: str,
        start_px: Optional[Tuple[float, float]] = None,
        allow_stairs: bool = True,
        floor: str = "Floor 2",
    ) -> Dict:
        """
        Compute shortest path using 4-direction A* with Manhattan heuristic.
        F(n) = G(n) + H(n)
        """
        floor_data = FLOORS.get(floor) or FLOORS["Floor 2"]
        f_dests = floor_data["destinations"]
        f_grid = floor_data["grid"]
        f_stairs = floor_data["stairs"]
        if start_px is None:
            start_px = tuple(floor_data["start"])

        if destination_key not in f_dests:
            return {"ok": False, "error": f"Invalid destination for {floor}: {destination_key}"}

        sx_px, sy_px = start_px
        if not (0 <= sx_px < GW * CELL and 0 <= sy_px < GH * CELL):
            return {"ok": False, "error": "Starting position is out of map bounds"}

        dest = f_dests[destination_key]
        dx_px, dy_px = dest["pt"]
        if not (0 <= dx_px < GW * CELL and 0 <= dy_px < GH * CELL):
            return {"ok": False, "error": "Destination is out of map bounds"}

        blocked_cells = self._blocked_cell_set()

        start_cell = self.snap_to_walkable(start_px, blocked_cells, grid_bytes=f_grid)
        if start_cell is None:
            return {"ok": False, "error": "Invalid or blocked starting position"}

        goal_cell = self.snap_to_walkable((dx_px, dy_px), blocked_cells, grid_bytes=f_grid)
        if goal_cell is None:
            return {"ok": False, "error": "Destination is blocked or unreachable"}

        def h_manhattan(a: Tuple[int, int], b: Tuple[int, int]) -> float:
            return float(abs(a[0] - b[0]) + abs(a[1] - b[1])) * self.config.normal_cost

        open_heap: List[Tuple[float, int, Tuple[int, int]]] = []
        tie = 0
        heapq.heappush(open_heap, (h_manhattan(start_cell, goal_cell), tie, start_cell))

        g_score: Dict[Tuple[int, int], float] = {start_cell: 0.0}
        parent: Dict[Tuple[int, int], Tuple[int, int]] = {}
        closed: set = set()

        goal_is_stairs = bool(dest.get("is_stairs"))
        found = False

        while open_heap:
            _, _, current = heapq.heappop(open_heap)
            if current in closed:
                continue
            if current == goal_cell:
                found = True
                break
            closed.add(current)

            cx, cy = current
            cur_g = g_score[current]

            for ddx, ddy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = cx + ddx, cy + ddy
                nb = (nx, ny)
                if nb in closed:
                    continue
                if not self.is_cell_walkable(nx, ny, blocked_cells, f_grid):
                    continue
                if not allow_stairs and not goal_is_stairs:
                    px = cell_to_px((nx, ny))
                    if any(z["x1"] <= px[0] <= z["x2"] and z["y1"] <= px[1] <= z["y2"] for z in f_stairs):
                        continue

                step_cost = self._cell_cost(nx, ny, f_grid, f_stairs)
                tentative_g = cur_g + step_cost

                if tentative_g < g_score.get(nb, math.inf):
                    g_score[nb] = tentative_g
                    parent[nb] = current
                    f_score = tentative_g + h_manhattan(nb, goal_cell)
                    tie += 1
                    heapq.heappush(open_heap, (f_score, tie, nb))

        if not found:
            return {
                "ok": False,
                "no_path": True,
                "error": f"No available safe path to {dest['name']}",
            }

        raw_cells: List[Tuple[int, int]] = []
        cur = goal_cell
        while cur != start_cell:
            raw_cells.append(cur)
            cur = parent[cur]
        raw_cells.append(start_cell)
        raw_cells.reverse()

        pts = [cell_to_px(c) for c in raw_cells]
        pts[0] = (float(sx_px), float(sy_px))
        if self.is_cell_walkable(*px_to_cell((dx_px, dy_px)), blocked_cells, f_grid):
            pts[-1] = (float(dx_px), float(dy_px))

        simplified = _simplify_points(pts)
        length_px = sum(
            math.hypot(simplified[i + 1][0] - simplified[i][0], simplified[i + 1][1] - simplified[i][1])
            for i in range(len(simplified) - 1)
        )
        meters = length_px / PX_PER_METER
        eta_min = max(1, int(math.ceil(meters / WALK_SPEED_MPS / 60.0)))
        steps = build_route_steps(simplified)
        has_stairs = goal_is_stairs or any(
            any(z["x1"] <= p[0] <= z["x2"] and z["y1"] <= p[1] <= z["y2"] for z in f_stairs)
            for p in simplified
        )

        return {
            "ok": True,
            "floor": floor,
            "destination_key": destination_key,
            "destination_name": dest["name"],
            "start": [round(sx_px, 1), round(sy_px, 1)],
            "goal": [round(simplified[-1][0], 1), round(simplified[-1][1], 1)],
            "points": [[round(p[0], 1), round(p[1], 1)] for p in simplified],
            "raw_cell_count": len(raw_cells),
            "length_px": round(length_px, 1),
            "meters": round(meters, 1),
            "eta_min": eta_min,
            "steps": steps,
            "has_stairs": has_stairs,
            "algorithm": "A* (4-dir Manhattan)",
        }

    def route_affected_by_obstacle(
        self,
        route_points: List[List[float]],
        obs_x: float,
        obs_y: float,
        radius_px: float,
    ) -> bool:
        """Check if an obstacle circle intersects any segment of the route."""
        if not route_points or len(route_points) < 2:
            return False
        for i in range(len(route_points) - 1):
            dist = _point_to_segment_dist(
                (obs_x, obs_y),
                (route_points[i][0], route_points[i][1]),
                (route_points[i + 1][0], route_points[i + 1][1]),
            )
            if dist <= radius_px + 6.0:
                return True
        return False

    def project_obstacle_ahead(
        self,
        route_points: List[List[float]],
        user_pos: Tuple[float, float],
        distance_cm: Optional[float],
    ) -> Tuple[float, float]:
        """Place a sensor-detected obstacle ahead of the user along the route."""
        dist_px = max(18.0, min(140.0, ((distance_cm or 60.0) / 100.0) * PX_PER_METER))
        if not route_points or len(route_points) < 2:
            return (user_pos[0], user_pos[1] - dist_px)
        # Find nearest segment and project forward along route
        best_idx = 0
        best_d = math.inf
        for i in range(len(route_points) - 1):
            d = _point_to_segment_dist(user_pos, route_points[i], route_points[i + 1])
            if d < best_d:
                best_d = d
                best_idx = i
        p1 = route_points[best_idx]
        p2 = route_points[best_idx + 1]
        vx, vy = p2[0] - p1[0], p2[1] - p1[1]
        seg_len = math.hypot(vx, vy) or 1.0
        ux, uy = vx / seg_len, vy / seg_len
        ox = max(8.0, min(GW * CELL - 8.0, user_pos[0] + ux * dist_px))
        oy = max(8.0, min(GH * CELL - 8.0, user_pos[1] + uy * dist_px))
        return (ox, oy)

    def should_process_sensor_obstacle(self, obstacle_flag: bool, distance_cm: Optional[float]) -> bool:
        """Filter noisy readings using threshold + confirmation count + cooldown."""
        if not obstacle_flag:
            self._sensor_confirm_streak = 0
            return False
        if distance_cm is not None and distance_cm > self.config.obstacle_threshold_cm:
            self._sensor_confirm_streak = 0
            return False
        self._sensor_confirm_streak += 1
        if self._sensor_confirm_streak < self.config.obstacle_confirm_count:
            return False
        now = time.time()
        if now - self._last_reroute_ts < self.config.reroute_cooldown_s:
            return False
        self._last_reroute_ts = now
        return True


def _heading_deg(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    return (math.degrees(math.atan2(b[0] - a[0], -(b[1] - a[1]))) + 360.0) % 360.0


def _simplify_points(pts: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    if len(pts) <= 2:
        return pts
    out = [pts[0]]
    for i in range(1, len(pts) - 1):
        h1 = _heading_deg(out[-1], pts[i])
        h2 = _heading_deg(pts[i], pts[i + 1])
        turn = abs(((h1 - h2 + 540.0) % 360.0) - 180.0)
        if turn > 8.0:
            out.append(pts[i])
    out.append(pts[-1])
    return out


def _point_to_segment_dist(p: Tuple[float, float], a: Tuple[float, float], b: Tuple[float, float]) -> float:
    vx, vy = b[0] - a[0], b[1] - a[1]
    wx, wy = p[0] - a[0], p[1] - a[1]
    c1 = vx * wx + vy * wy
    if c1 <= 0:
        return math.hypot(p[0] - a[0], p[1] - a[1])
    c2 = vx * vx + vy * vy
    if c2 <= c1:
        return math.hypot(p[0] - b[0], p[1] - b[1])
    t = c1 / c2
    proj = (a[0] + t * vx, a[1] + t * vy)
    return math.hypot(p[0] - proj[0], p[1] - proj[1])


def classify_relative_direction(user_heading: Optional[float], next_heading: float) -> Tuple[str, Optional[float]]:
    """
    Classify turn direction using relative angle between user heading and next segment.
    Returns (direction_code, relative_angle_deg).
    If user_heading is None, returns ('PREVIEW_STRAIGHT', None) so callers don't
    fabricate real-world turn commands without orientation.
    """
    if user_heading is None:
        return ("PREVIEW", None)
    delta = ((next_heading - user_heading + 540.0) % 360.0) - 180.0
    if abs(delta) <= 20.0:
        return ("GO_STRAIGHT", round(delta, 1))
    if -60.0 <= delta < -20.0:
        return ("SLIGHT_LEFT", round(delta, 1))
    if delta < -60.0:
        return ("SHARP_LEFT", round(delta, 1))
    if 20.0 < delta <= 60.0:
        return ("SLIGHT_RIGHT", round(delta, 1))
    return ("SHARP_RIGHT", round(delta, 1))


def build_route_steps(pts: List[Tuple[float, float]]) -> List[Dict]:
    steps = []
    for i in range(len(pts) - 1):
        leg_px = math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
        leg_m = leg_px / PX_PER_METER
        seg_heading = _heading_deg(pts[i], pts[i + 1])
        turn = None
        rel_angle = 0.0
        stairs_here = is_stairs_px(pts[i + 1]) is not None
        if i + 2 < len(pts):
            next_h = _heading_deg(pts[i + 1], pts[i + 2])
            rel_angle = ((next_h - seg_heading + 540.0) % 360.0) - 180.0
            if abs(rel_angle) <= 20.0:
                turn = "straight"
            elif -60.0 <= rel_angle < -20.0:
                turn = "slight_left"
            elif rel_angle < -60.0:
                turn = "left"
            elif 20.0 < rel_angle <= 60.0:
                turn = "slight_right"
            else:
                turn = "right"
        steps.append({
            "from": [round(pts[i][0], 1), round(pts[i][1], 1)],
            "to": [round(pts[i + 1][0], 1), round(pts[i + 1][1], 1)],
            "meters": round(leg_m, 1),
            "heading_deg": round(seg_heading, 1),
            "then": turn,
            "relative_angle": round(rel_angle, 1),
            "stairs": stairs_here,
        })
    return steps
