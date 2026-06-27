"""GeoParquet-LOD reference implementation (spec 0.1.1-draft).

Public API:
    write(src, config, out)      -> WriteResult       (writer pipeline, §W3)
    WriterConfig                 -> config object      (§W2.2)
    GPLODReader(path)            -> partial-read reader (§9, §W12)
    validate_file(path)          -> agreement report   (§W11)
"""
from .config import WriterConfig
from .reader import GPLODReader
from .validate import validate_file
from .writer import WriteResult, write

__version__ = "0.1.1"

__all__ = ["WriterConfig", "GPLODReader", "validate_file", "WriteResult", "write", "__version__"]
