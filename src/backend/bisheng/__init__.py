from importlib import metadata

# from bisheng.processing.process import load_flow_from_json

try:
    # SetujuciGo to automatic modification
    __version__ = "3.1.0-alpha1-fix2"
except metadata.PackageNotFoundError:
    # Case where package metadata is not available.
    __version__ = ""
del metadata  # optional, avoids polluting the results of dir(__package__)
