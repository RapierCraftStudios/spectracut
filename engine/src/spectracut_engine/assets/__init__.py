"""assets: licence-clean asset sourcing (CC0 only: Poly Haven, ambientCG) routed through AlterLab, a per-production
ASSETS-MANIFEST.json, a remote (render-host) downloader, contact sheets, and Blender anti-tiling material helpers
(``antitile``, needs bpy; ``maps`` finds PBR files). Names are loaded lazily so ``antitile`` imports inside Blender's
python without pydantic. Binary downloads run on the render host, never on the orchestrator."""
from importlib import import_module

_LAZY = {"STOCK_LICENCES": "models", "check_stock_licence": "models", "AssetFile": "models", "AssetRecord": "models", "Manifest": "models", "LicenceError": "models",
         "check_licence": "models", "LICENCE_URLS": "models", "AlterLabRoute": "route", "Fetcher": "route",
         "FetchError": "route", "load_alterlab_key": "route"}
_MODULES = {"stock_video", "sources", "manifest", "plan", "contact", "maps", "antitile", "models", "route"}
__all__ = sorted(_LAZY) + sorted(_MODULES - {"models", "route"})


def __getattr__(name):
    if name in _LAZY:
        return getattr(import_module(f".{_LAZY[name]}", __name__), name)
    if name in _MODULES:
        return import_module(f".{name}", __name__)
    raise AttributeError(name)
