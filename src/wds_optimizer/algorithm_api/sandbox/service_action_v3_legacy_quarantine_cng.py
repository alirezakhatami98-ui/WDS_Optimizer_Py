"""Windows CNG ECDSA P-256 signature verification adapter.

The adapter accepts public keys only. It does not provision trust, authenticate
providers, authorize evidence, or alter lifecycle/quarantine state.
"""
from __future__ import annotations

import ctypes
import os
from typing import Protocol

from .service_action_v3_legacy_quarantine_crypto_profile import (
    decode_signature_base64url,
    sec1_uncompressed_to_cng_public_blob,
    signing_digest,
)

STATUS_SUCCESS = 0x00000000
STATUS_INVALID_SIGNATURE = 0xC000A000
BCRYPT_ECDSA_P256_ALGORITHM = "ECDSA_P256"
BCRYPT_ECCPUBLIC_BLOB = "ECCPUBLICBLOB"


class CngVerificationError(RuntimeError):
    """CNG could not complete the requested verification operation."""


class CngStatusError(CngVerificationError):
    def __init__(self, operation: str, status: int):
        self.operation = operation
        self.status = status & 0xFFFFFFFF
        super().__init__(f"{operation} failed with NTSTATUS 0x{self.status:08X}.")


class CngCleanupError(CngVerificationError):
    def __init__(self, failures: tuple[Exception, ...]):
        self.failures = failures
        super().__init__(f"CNG handle cleanup failed ({len(failures)} error(s)); handle state is uncertain.")


class CngApi(Protocol):
    def open_algorithm_provider(self) -> object: ...
    def import_public_key(self, algorithm_handle: object, public_blob: bytes) -> object: ...
    def verify_signature(self, key_handle: object, digest: bytes, signature: bytes) -> int: ...
    def destroy_key(self, key_handle: object) -> None: ...
    def close_algorithm_provider(self, algorithm_handle: object) -> None: ...


class WindowsCngApi:
    """Thin ctypes wrapper over bcrypt.dll; construction is Windows-only."""

    def __init__(self) -> None:
        if os.name != "nt":
            raise OSError("Windows CNG is available only on Windows.")
        self._dll = ctypes.WinDLL("bcrypt", use_last_error=True)
        self._open = self._dll.BCryptOpenAlgorithmProvider
        self._open.argtypes = [
            ctypes.POINTER(ctypes.c_void_p), ctypes.c_wchar_p,
            ctypes.c_wchar_p, ctypes.c_ulong,
        ]
        self._open.restype = ctypes.c_long

        self._import = self._dll.BCryptImportKeyPair
        self._import.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_ubyte), ctypes.c_ulong, ctypes.c_ulong,
        ]
        self._import.restype = ctypes.c_long

        self._verify = self._dll.BCryptVerifySignature
        self._verify.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_ubyte), ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ubyte), ctypes.c_ulong, ctypes.c_ulong,
        ]
        self._verify.restype = ctypes.c_long

        self._destroy = self._dll.BCryptDestroyKey
        self._destroy.argtypes = [ctypes.c_void_p]
        self._destroy.restype = ctypes.c_long

        self._close = self._dll.BCryptCloseAlgorithmProvider
        self._close.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self._close.restype = ctypes.c_long

    @staticmethod
    def _checked(operation: str, status: int) -> None:
        normalized = int(status) & 0xFFFFFFFF
        if normalized != STATUS_SUCCESS:
            raise CngStatusError(operation, normalized)

    @staticmethod
    def _byte_pointer(data: bytes):
        storage = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        return storage, ctypes.cast(storage, ctypes.POINTER(ctypes.c_ubyte))

    def open_algorithm_provider(self) -> object:
        handle = ctypes.c_void_p()
        status = self._open(
            ctypes.byref(handle), BCRYPT_ECDSA_P256_ALGORITHM, None, 0
        )
        self._checked("BCryptOpenAlgorithmProvider", status)
        if not handle.value:
            raise CngVerificationError("BCryptOpenAlgorithmProvider returned a null handle.")
        return handle

    def import_public_key(self, algorithm_handle: object, public_blob: bytes) -> object:
        storage, pointer = self._byte_pointer(public_blob)
        handle = ctypes.c_void_p()
        status = self._import(
            algorithm_handle, None, BCRYPT_ECCPUBLIC_BLOB,
            ctypes.byref(handle), pointer, len(public_blob), 0,
        )
        self._checked("BCryptImportKeyPair", status)
        if not handle.value:
            raise CngVerificationError("BCryptImportKeyPair returned a null key handle.")
        _ = storage
        return handle

    def verify_signature(self, key_handle: object, digest: bytes, signature: bytes) -> int:
        digest_storage, digest_pointer = self._byte_pointer(digest)
        signature_storage, signature_pointer = self._byte_pointer(signature)
        status = self._verify(
            key_handle, None, digest_pointer, len(digest),
            signature_pointer, len(signature), 0,
        )
        _ = (digest_storage, signature_storage)
        return int(status) & 0xFFFFFFFF

    def destroy_key(self, key_handle: object) -> None:
        self._checked("BCryptDestroyKey", self._destroy(key_handle))

    def close_algorithm_provider(self, algorithm_handle: object) -> None:
        self._checked(
            "BCryptCloseAlgorithmProvider", self._close(algorithm_handle, 0)
        )


class CngEcdsaP256Verifier:
    """Verify one canonical P-256/SHA-256/P1363 signature using an injected CNG API."""

    def __init__(self, api: CngApi):
        required = (
            "open_algorithm_provider", "import_public_key", "verify_signature",
            "destroy_key", "close_algorithm_provider",
        )
        if any(not callable(getattr(api, name, None)) for name in required):
            raise TypeError("api does not implement the CngApi contract.")
        self._api = api

    def verify(
        self,
        *,
        canonical_envelope: bytes,
        signature_base64url: str,
        public_key_sec1: bytes,
    ) -> bool:
        digest = signing_digest(canonical_envelope)
        signature = decode_signature_base64url(signature_base64url)
        public_blob = sec1_uncompressed_to_cng_public_blob(public_key_sec1)

        algorithm_handle = self._api.open_algorithm_provider()
        key_handle = None
        result = None
        primary_error: BaseException | None = None
        try:
            key_handle = self._api.import_public_key(algorithm_handle, public_blob)
            status = int(self._api.verify_signature(key_handle, digest, signature)) & 0xFFFFFFFF
            if status == STATUS_SUCCESS:
                result = True
            elif status == STATUS_INVALID_SIGNATURE:
                result = False
            else:
                raise CngStatusError("BCryptVerifySignature", status)
        except BaseException as exc:
            primary_error = exc

        cleanup_failures: list[Exception] = []
        if key_handle is not None:
            try:
                self._api.destroy_key(key_handle)
            except Exception as exc:
                cleanup_failures.append(exc)
        try:
            self._api.close_algorithm_provider(algorithm_handle)
        except Exception as exc:
            cleanup_failures.append(exc)

        if primary_error is not None:
            if cleanup_failures:
                raise CngCleanupError(tuple(cleanup_failures)) from primary_error
            raise primary_error
        if cleanup_failures:
            raise CngCleanupError(tuple(cleanup_failures))
        return bool(result)


__all__ = [
    "BCRYPT_ECCPUBLIC_BLOB",
    "BCRYPT_ECDSA_P256_ALGORITHM",
    "CngCleanupError",
    "CngEcdsaP256Verifier",
    "CngStatusError",
    "CngVerificationError",
    "STATUS_INVALID_SIGNATURE",
    "STATUS_SUCCESS",
    "WindowsCngApi",
]
