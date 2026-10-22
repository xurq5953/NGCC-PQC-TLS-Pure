"""Compose the closed native groups without hiding other built capabilities."""
from __future__ import annotations
import hashlib

from native.core import launcher
from tools.contracts.canonical_encoding import load_json
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate


class RegistryRunner:
    def __init__(self):
        groups = (
            ('baseline', launcher.REGISTRATIONS, launcher.BINARY, 'p03-native-crypto-runner'),
            ('aigis', launcher.REPO/'native/external/pqmagic-aigis-sig/registrations.json',
             launcher.BUILD_ROOT/'pqfin-aigis-native', 'p04-aigis-native-runner'),
            ('kem', launcher.REPO/'native/kem/registrations.json',
             launcher.BUILD_ROOT/'pqfin-kem-native', 'p04-kem-native-runner'),
        )
        self.runners, self.manifests, self._capabilities = [], [], []
        for group, declaration, binary, entrypoint in groups:
            manifests = load_json(declaration.read_bytes())
            if not isinstance(manifests, list) or not manifests:
                raise ContractError('SOURCE_UNVERIFIED', 'Registered native group has no validated declarations')
            for manifest in manifests:
                validate('algorithm_manifest', manifest)
                if manifest['entrypoint_id'] != entrypoint:
                    raise ContractError('SOURCE_UNVERIFIED', 'Manifest differs from its closed executable registration')
            if binary.is_symlink():
                raise ContractError('SOURCE_UNVERIFIED', 'Registered native binary is symlinked')
            if not binary.exists():
                self.manifests.extend(manifests)
                self._capabilities.extend(self._unavailable(manifest) for manifest in manifests)
                continue
            # NativeRunner checks source/library/binary provenance before its
            # real selftest. Source/contract/runtime errors remain fail-closed;
            # they are never disguised as a missing optional build.
            try:
                runner = launcher.NativeRunner(group)
            except ContractError as error:
                # These errors arise only after provenance checks, while the
                # real initialization test is running. Declaration/schema or
                # source failures are deliberately outside this classification.
                if error.code not in {'SELFTEST_FAILED','NATIVE_FAILURE','NATIVE_TIMEOUT','RESULT_INCOMPLETE'}:
                    raise
                digest=hashlib.sha256(binary.read_bytes()).hexdigest()
                self.manifests.extend(manifests)
                for manifest in manifests:
                    value=self._unavailable(manifest)
                    value.update(built=True, reason_code=error.code, binary_sha256=digest,
                                 build_id=('p03-' if group=='baseline' else 'p04-')+digest[:24])
                    validate('effective_capabilities',value)
                    self._capabilities.append(value)
                continue
            self.runners.append(runner)
            self.manifests.extend(runner.manifests)
            self._capabilities.extend(runner._capabilities)
        # NGCC ZIP-backed modules have their own build provenance. They reuse
        # the native task protocol without changing the frozen baseline build.
        from native.ngcc.runner import NgccRunner, registrations
        from native.ngcc.build_native import binary_path
        for row, manifest in registrations():
            validate('algorithm_manifest', manifest)
            binary = binary_path(row)
            if binary.is_symlink():
                raise ContractError('SOURCE_UNVERIFIED', 'NGCC native binary is symlinked')
            if not binary.exists():
                self.manifests.append(manifest)
                self._capabilities.append(self._unavailable(manifest))
                continue
            try:
                runner = NgccRunner(row)
            except ContractError as error:
                if error.code not in {'SELFTEST_FAILED', 'NATIVE_FAILURE', 'NATIVE_TIMEOUT', 'RESULT_INCOMPLETE'}:
                    raise
                value = self._unavailable(manifest)
                checksum = hashlib.sha256(binary.read_bytes()).hexdigest()
                value.update(built=True, reason_code=error.code, binary_sha256=checksum, build_id='ngcc-' + checksum[:24])
                validate('effective_capabilities', value)
                self.manifests.append(manifest)
                self._capabilities.append(value)
                continue
            self.runners.append(runner)
            self.manifests.extend(runner.manifests)
            self._capabilities.extend(runner._capabilities)
        triples = [tuple(item[k] for k in ('algorithm_id','parameter_set_id','implementation_id')) for item in self.manifests]
        if len(triples) != len(set(triples)):
            raise ContractError('CONTENT_CONFLICT', 'Native registry contains ambiguous declarations')

    @staticmethod
    def _unavailable(manifest):
        value = {'schema_version':'1.0.0', **{k:manifest[k] for k in ('algorithm_id','parameter_set_id','implementation_id')},
                 'declared':True, 'built':False, 'selftest_passed':False, 'runtime_compatible':False,
                 'available':False, 'reason_code':'NATIVE_UNAVAILABLE', 'build_id':None, 'binary_sha256':None,
                 'requested_implementation':'auto', 'actual_implementation':'unknown', 'implementation_evidence':None}
        validate('effective_capabilities',value)
        return value

    def execute(self,triple,operation,**kwargs):
        if set(triple) != {'algorithm_id','parameter_set_id','implementation_id'}:
            raise ContractError('NATIVE_INPUT_INVALID','An exact registered algorithm triple is required')
        manifest=next((item for item in self.manifests if all(item[k]==v for k,v in triple.items())),None)
        if manifest is None:
            raise ContractError('UNKNOWN_IMPLEMENTATION','Selection is outside the closed native registry')
        capability=next(item for item in self._capabilities if all(item[k]==v for k,v in triple.items()))
        if not capability['available']:
            raise ContractError(capability['reason_code'],'Registered native capability is unavailable')
        runner=next(item for item in self.runners if manifest in item.manifests)
        return runner.execute(triple,operation,**kwargs)
