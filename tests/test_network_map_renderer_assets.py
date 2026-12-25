from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
ASSET_DIR = ROOT / "src" / "wds_optimizer" / "app" / "static"


def test_network_map_renderer_assets_are_present_and_linked():
    renderer = ASSET_DIR / "network_map_renderer.js"
    stylesheet = ASSET_DIR / "network_map_renderer.css"
    demo = ASSET_DIR / "network_map_demo.html"

    assert renderer.is_file()
    assert stylesheet.is_file()
    assert demo.is_file()

    html = demo.read_text(encoding="utf-8")
    assert 'href="network_map_renderer.css"' in html
    assert 'src="network_map_renderer.js"' in html
    assert "WDSNetworkMap.mount" in html
    assert all(("data-mode=\"" + mode + "\"") in html for mode in ("preview", "pressure", "velocity", "diameter"))


def test_renderer_exposes_schema_validation_and_browser_local_mount():
    source = (ASSET_DIR / "network_map_renderer.js").read_text(encoding="utf-8")

    assert 'payload.schema_version !== 1' in source
    assert 'payload.coordinate_space !== "model_xy"' in source
    assert "global.WDSNetworkMap=Object.freeze({mount,validatePayload:validate})" in source
    assert 'data-action="clear"' in source
    assert 'const selection=target&&svg.contains(target)?{kind:target.dataset.kind,id:target.dataset.id}:null;' in source
    assert 'if(shouldSelect)inspect(selection.kind,selection.id);' in source
    assert "svg.addEventListener(\"click\"" not in source
    assert "setSelection" in source
    assert "focusSelection" in source
    assert "function focusSelection(kind,id)" in source
    assert "points.forEach(([x,y])" in source
    assert "Math.min(...xs)" not in source
    assert "Math.max(...xs)" not in source
    assert "onSelection({kind,id})" in source
    assert "return {getSelection:()=>selected,setSelection,focusSelection,clearSelection:clear,fit,destroy:()=>root.replaceChildren()};" in source
    assert "st.rerun" not in source
    assert "streamlit" not in source.lower()
    assert "function paintVisualization()" in source
    assert "valueState" in source
    assert "is-fixed" in source
    assert "wds-map__legend" in source


def test_renderer_assets_do_not_require_a_runtime_cdn():
    for path in (
        ASSET_DIR / "network_map_renderer.js",
        ASSET_DIR / "network_map_renderer.css",
        ASSET_DIR / "network_map_demo.html",
    ):
        source = path.read_text(encoding="utf-8").lower()
        assert "https://" not in source
        assert "http://" not in source.replace('http://www.w3.org/2000/svg', "")


def test_renderer_javascript_syntax_when_node_is_available():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed; run node --check manually.")
    renderer = ASSET_DIR / "network_map_renderer.js"
    subprocess.run([node, "--check", str(renderer)], check=True, capture_output=True, text=True)
