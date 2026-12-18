"""The doorbell's delivery types (2026-12-18): the satellite's local port accepts exactly the types the voice gateway
sends. A type the satellite does not know is read as None, so a new gateway type would silently lose the reminder rule."""
import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _assigned(path, name):
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} not found in {path}")


def test_satellite_accepts_every_gateway_delivery_type():
    gateway = _assigned(ROOT / "voice_gateway" / "satelite_modo.py", "MOTIVO_DA_ENTREGA")
    satellite = _assigned(ROOT / "satellite" / "program" / "porta_local.py", "_TIPOS_ENTREGA")
    assert set(satellite) == set(gateway)
