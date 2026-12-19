from . import aestimo
from .aestimo import run_aestimo, StructureFrom, output_directory
from . import config
from . import database
from . import intersubband_optical_transitions

import os

localpath = lambda fname: os.path.abspath(
    os.path.join(os.path.dirname(__file__), fname)
)

# load module docstring
with open(localpath("README.md")) as _readme:
    __doc__ = _readme.read()

__version__ = aestimo.__version__
