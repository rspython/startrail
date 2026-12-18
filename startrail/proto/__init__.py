"""Compiled gRPC / Protobuf bindings generated from CIG's official sc.game.telemetry.v1 protos.

See LICENSES/LicenseRef-StarCitizen-Developer-Terms.txt and NOTICE for licence terms.
"""

from pathlib import Path
import sys

_PROTO_ROOT = str(Path(__file__).resolve().parent)
if _PROTO_ROOT not in sys.path:
    sys.path.insert(0, _PROTO_ROOT)

from sc.game.telemetry.v1 import api_pb2, api_pb2_grpc, types_pb2  # noqa: E402

__all__ = ["api_pb2", "api_pb2_grpc", "types_pb2"]
