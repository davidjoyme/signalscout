from . import ashby, greenhouse, lever
from .base import BoardNotFound, Posting

COLLECTORS = {m.ats: m for m in (greenhouse, lever, ashby)}

__all__ = ["COLLECTORS", "BoardNotFound", "Posting"]
