"""Controlled subprocess adapter for B07; no algorithm branches in callers."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import uuid
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from native.core.process_control import execution_callbacks, wait_process
from native.platform_support import assert_native_binary, cache_root, data_root, environment_lock, library_name
from tools.contracts.canonical_encoding import load_json as strict_json_loads
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate

REPO = Path(__file__).resolve().parents[2]
PRIVATE_ROOT = data_root() / 'native'
BUILD_ROOT = cache_root() / 'native'
BINARY = BUILD_ROOT / 'pqfin-native'
REGISTRATIONS = REPO / 'native/baseline/registrations.json'


def _private_directory(path: Path) -> None:
    if path.is_symlink() or path.resolve() != path or not path.is_relative_to(PRIVATE_ROOT):
        raise ContractError('KEY_REF_INVALID', 'Native storage is outside the controlled Linux root')
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o777 != 0o700:
        raise ContractError('KEY_REF_INVALID', 'Native storage requires owned mode 0700')


def _write(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())


def _remove_task_workspace(workspace: Path) -> None:
    frozen = PRIVATE_ROOT
    if (workspace.resolve() != workspace or workspace.is_symlink() or not workspace.is_relative_to(frozen)
            or not workspace.name.startswith('task-') or len(workspace.name) != 37
            or any(char not in '0123456789abcdef' for char in workspace.name[5:])
            or workspace.stat().st_uid != os.getuid() or workspace.stat().st_mode & 0o777 != 0o700):
        raise ContractError('KEY_REF_INVALID', 'Refusing cleanup of an unowned native workspace')
    shutil.rmtree(workspace)


@dataclass(frozen=True)
class Execution:
    result: dict
    workspace: Path
    events: tuple[dict, ...]
    stderr: str

    def __enter__(self):
        return self

    def __exit__(self, *exception):
        self.cleanup()

    def cleanup(self):
        """After consuming binary outputs, remove this operation's private copies."""
        if self.workspace.exists():
            _remove_task_workspace(self.workspace)

    def read(self, ref: str) -> bytes:
        validate('controlled_ref', ref)
        path = self.workspace / ref
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, 'rb') as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid() or info.st_mode & 0o777 != 0o600:
                raise ContractError('KEY_REF_INVALID', 'Native artifact permissions or file type are invalid')
            if info.st_size > 64 * 1024 * 1024:
                raise ContractError('LIMIT_EXCEEDED', 'Native artifact exceeds key bound')
            return source.read()


class NativeRunner:
    """Registry owns argv/binary; task never accepts path, cwd, shell or library."""
    def __init__(self, registry_group='baseline'):
        # Internal, closed registry group. No HTTP string selects a path or
        # executable; upper layers resolve an exact triple via RegistryRunner.
        groups = {
            'baseline': (REGISTRATIONS, BINARY, 'p03-native-crypto-runner', 'auto'),
            'aigis': (REPO / 'native/external/pqmagic-aigis-sig/registrations.json', BUILD_ROOT / 'pqfin-aigis-native', 'p04-aigis-native-runner', 'ref'),
            'kem': (REPO / 'native/kem/registrations.json', BUILD_ROOT / 'pqfin-kem-native', 'p04-kem-native-runner', 'auto'),
        }
        if registry_group not in groups:
            raise ContractError('NATIVE_UNAVAILABLE', 'Registry group is outside the executable whitelist')
        registration, self.binary, entrypoint, self.actual_implementation = groups[registry_group]
        self.registry_group = registry_group
        self.manifests = strict_json_loads(registration.read_bytes())
        for manifest in self.manifests:
            validate('algorithm_manifest', manifest)
        if not self.binary.is_file() or self.binary.is_symlink():
            raise ContractError('NATIVE_UNAVAILABLE', 'Registered native binary has not been built')
        try:
            assert_native_binary(self.binary)
        except RuntimeError as error:
            raise ContractError('NATIVE_UNAVAILABLE', str(error)) from error
        self.binary_sha256 = hashlib.sha256(self.binary.read_bytes()).hexdigest()
        from .build import compile_sources
        provenance = strict_json_loads((BUILD_ROOT / 'build-provenance.json').read_bytes())
        if provenance['sources'] != compile_sources() or provenance['binaries'].get(self.binary.name) != self.binary_sha256:
            raise ContractError('SOURCE_UNVERIFIED', 'Native binary is not bound to the current compile sources')
        lock = strict_json_loads(environment_lock().read_bytes())
        for name in (library_name("crypto", 3), library_name("oqs")):
            path = REPO / '.runtime/crypto/install/lib' / name
            if hashlib.sha256(path.read_bytes()).hexdigest() != lock['native_artifact_sha256'][str(path)]:
                raise ContractError('SOURCE_UNVERIFIED', 'Linked native dependency differs from the frozen P01 library')
        if any(m['entrypoint_id'] != entrypoint for m in self.manifests):
            raise ContractError('NATIVE_UNAVAILABLE', 'Manifest entrypoint is outside the executable whitelist')
        self.build_id = ('p03-' if registry_group == 'baseline' else 'p04-') + self.binary_sha256[:24]
        self._initializing = True
        self._capabilities = self.selftest_capabilities()
        self._initializing = False

    def capability(self, manifest: dict, *, requested='auto', cpu_features=None) -> dict:
        """Only auto is proven for baseline dispatch; explicit optimized requests fail."""
        required = set(manifest['required_cpu_features'])
        incompatible = cpu_features is not None and not required <= set(cpu_features)
        proven_request = requested == 'auto' or (requested == 'ref' and self.actual_implementation == 'ref')
        reason = 'CPU_INCOMPATIBLE' if incompatible else 'IMPLEMENTATION_UNVERIFIED' if not proven_request else None
        return {
            'schema_version': '1.0.0',
            'algorithm_id': manifest['algorithm_id'], 'parameter_set_id': manifest['parameter_set_id'],
            'implementation_id': manifest['implementation_id'],
            'declared': True, 'built': True, 'selftest_passed': False,
            'runtime_compatible': not incompatible, 'available': False,
            'reason_code': reason or 'SELFTEST_FAILED', 'build_id': self.build_id,
            'binary_sha256': self.binary_sha256, 'requested_implementation': requested,
            'actual_implementation': self.actual_implementation,
            'implementation_evidence': 'p03-linked-source-selftest',
        }

    def selftest_capabilities(self) -> list[dict]:
        values = []
        for manifest in self.manifests:
            triple = {k: manifest[k] for k in ('algorithm_id', 'parameter_set_id', 'implementation_id')}
            if manifest['kind'] == 'kem':
                values.append(self._kem_selftest(manifest, triple))
                continue
            with ExitStack() as stack:
                keys = stack.enter_context(self.execute(triple, 'keygen', output_refs=['selftest-public', 'selftest-private']))
                original = b'PQFIN-INITIALIZATION-SELFTEST-V1'
                signed = stack.enter_context(self.execute(triple, 'sign_batch', key_ref='selftest-private', message_refs=['selftest-message'], output_refs=['selftest-signature'], inputs={
                    'selftest-private': keys.read('selftest-private'), 'selftest-private.meta': keys.read('selftest-private.meta'),
                    'selftest-message': original,
                }))
                verified = stack.enter_context(self.execute(triple, 'verify_batch', key_ref='selftest-public', message_refs=['selftest-message'], signature_refs=['selftest-signature'], inputs={
                    'selftest-public': keys.read('selftest-public'), 'selftest-public.meta': keys.read('selftest-public.meta'),
                    'selftest-message': original, 'selftest-signature': signed.read('selftest-signature'),
                }))
                if len(verified.result['items']) != 1 or verified.result['items'][0]['valid'] is not True:
                    raise ContractError('SELFTEST_FAILED', 'Registered adapter failed initialization selftest')
                _private_directory(PRIVATE_ROOT / 'evidence')
                proof_ref = 'p03-selftest-' + uuid.uuid4().hex
                proof = dict(schema_version='1.0.0', **triple, source_commit=manifest['source_commit'],
                             binary_sha256=self.binary_sha256, build_id=self.build_id,
                             public_key_sha256=hashlib.sha256(keys.read('selftest-public')).hexdigest(),
                             task_ids=[item.result['task_id'] for item in (keys, signed, verified)],
                             verified=True, actual_implementation=self.actual_implementation,
                             dispatch_limit='Only the registered build and its proven implementation are available')
                _write(PRIVATE_ROOT / 'evidence' / (proof_ref + '.json'), json.dumps(proof, separators=(',', ':')).encode('ascii'))
                cap = self.capability(manifest)
                cap.update(selftest_passed=True, available=True, reason_code=None, implementation_evidence=proof_ref)
                validate('effective_capabilities', cap, manifest=manifest)
                values.append(cap)

        return values

    def _kem_selftest(self, manifest, triple):
        with ExitStack() as stack:
            keys = stack.enter_context(self.execute(triple, 'keygen', output_refs=['selftest-public', 'selftest-private']))
            roundtrip = stack.enter_context(self.execute(triple, 'kem_roundtrip'))
            if roundtrip.result['shared_secret_match'] is not True or roundtrip.result['shared_secret_length'] != 32:
                raise ContractError('SELFTEST_FAILED', 'KEM initialization did not produce matching real secrets')
            _private_directory(PRIVATE_ROOT / 'evidence')
            proof_ref = 'p04-kem-selftest-' + uuid.uuid4().hex
            proof = dict(schema_version='1.0.0', **triple, source_commit=manifest['source_commit'],
                         binary_sha256=self.binary_sha256, build_id=self.build_id,
                         public_key_sha256=hashlib.sha256(keys.read('selftest-public')).hexdigest(),
                         task_ids=[keys.result['task_id'], roundtrip.result['task_id']],
                         shared_secret_match=True, shared_secret_length=32, actual_implementation='auto')
            _write(PRIVATE_ROOT / 'evidence' / (proof_ref + '.json'), json.dumps(proof, separators=(',', ':')).encode('ascii'))
            cap = self.capability(manifest)
            cap.update(selftest_passed=True, available=True, reason_code=None, implementation_evidence=proof_ref)
            validate('effective_capabilities', cap, manifest=manifest)
            return cap

    def execute(self, triple: dict, operation: str, *, key_ref=None, message_refs=(), signature_refs=(),
                ciphertext_ref=None, output_refs=(), iterations=None, inputs=None, timeout=120,
                requested_implementation='auto', cpu_features=None,
                cancellation_check=None, process_observer=None) -> Execution:
        cancellation_check, process_observer = execution_callbacks(cancellation_check, process_observer)
        if set(triple) != {'algorithm_id', 'parameter_set_id', 'implementation_id'}:
            raise ContractError('NATIVE_INPUT_INVALID', 'Algorithm selection requires the exact registered triple')
        manifest = next((m for m in self.manifests if all(m[k] == v for k, v in triple.items())), None)
        if manifest is None:
            raise ContractError('UNKNOWN_IMPLEMENTATION', 'Selection is not a server-registered implementation')
        if requested_implementation != 'auto' and not (requested_implementation == 'ref' and self.actual_implementation == 'ref'):
            raise ContractError('IMPLEMENTATION_UNVERIFIED', 'Requested dispatch has no implementation evidence')
        if cpu_features is not None and not set(manifest['required_cpu_features']) <= set(cpu_features):
            raise ContractError('CPU_INCOMPATIBLE', 'Required CPU features are unavailable')
        if hashlib.sha256(self.binary.read_bytes()).hexdigest() != self.binary_sha256:
            raise ContractError('SOURCE_UNVERIFIED', 'Registered native binary changed after initialization')
        task = dict(schema_version='1.0.0', task_id=str(uuid.uuid4()), operation=operation, **triple,
                    key_ref=key_ref, message_refs=list(message_refs), signature_refs=list(signature_refs),
                    ciphertext_ref=ciphertext_ref, output_refs=list(output_refs), iterations=iterations)
        if self._initializing:
            # Bootstrap selftests check the exact manifest and structure; no
            # capability is published until all real verification calls finish.
            validate('crypto_task', task, manifest=manifest)
        else:
            validate('crypto_task', task, manifests=self.manifests, capabilities=self._capabilities)
        _private_directory(PRIVATE_ROOT)
        workspace = PRIVATE_ROOT / ('task-' + uuid.uuid4().hex)
        _private_directory(workspace)
        try:
            for ref, data in (inputs or {}).items():
                validate('controlled_ref', ref)
                if ref == 'result.json' or ref.startswith('task-') or ref in task['output_refs'] or not isinstance(data, bytes):
                    raise ContractError('KEY_REF_INVALID', 'Invalid controlled input reference')
                if len(data) > 64 * 1024 * 1024:
                    raise ContractError('LIMIT_EXCEEDED', 'Input exceeds global key bound')
                _write(workspace / ref, data)
            task_ref = 'task-' + task['task_id'] + '.json'
            _write(workspace / task_ref, json.dumps(task, separators=(',', ':')).encode('ascii'))
            env = {k: os.environ[k] for k in ('PATH', 'LANG', 'LC_ALL') if k in os.environ}
            env['OPENSSL_CONF'] = '/dev/null'
            with (workspace / 'stdout.log').open('xb') as stdout, (workspace / 'stderr.log').open('xb') as stderr:
                os.chmod(stdout.name, 0o600); os.chmod(stderr.name, 0o600)
                argv = [str(self.binary), '--task', str(workspace / task_ref), '--out', str(workspace)]
                if process_observer is not None:
                    process_observer(dict(kind='native', phase='prepared', workspace=str(workspace),
                                          command_sha256=hashlib.sha256(b'\0'.join(os.fsencode(a) for a in argv)+b'\0').hexdigest()))
                proc = subprocess.Popen(argv,
                                        cwd=workspace, env=env, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                        start_new_session=True)
                try:
                    wait_process(proc, timeout, kind='native', cancellation_check=cancellation_check,
                                 process_observer=process_observer)
                except subprocess.TimeoutExpired as error:
                    raise ContractError('NATIVE_TIMEOUT', 'Native task exceeded the controlled timeout') from error
            if any((workspace / name).stat().st_size > 1024 * 1024 for name in ('stdout.log', 'stderr.log')):
                raise ContractError('RESULT_INCOMPLETE', 'Native output exceeded the bounded event stream')
            diagnostic = (workspace / 'stderr.log').read_text('utf-8', errors='strict')
            if not (workspace / 'result.json').is_file():
                reason = {2: 'NATIVE_INPUT_INVALID', 3: 'NATIVE_UNAVAILABLE', 4: 'NATIVE_FAILURE'}.get(proc.returncode, 'NATIVE_FAILURE' if proc.returncode else 'RESULT_INCOMPLETE')
                raise ContractError(reason, 'Native process has no complete final result')
            raw = (workspace / 'stdout.log').read_bytes()
            if not raw.endswith(b'\n'):
                raise ContractError('RESULT_INCOMPLETE', 'Native event stream is incomplete')
            events = tuple(strict_json_loads(line) for line in raw.splitlines())
            for event in events:
                validate('native_event', event)
            if not events or events[0]['event_type'] != 'STARTED' or events[-1]['event_type'] not in ('RESULT_WRITTEN', 'ERROR') or any(e['task_id'] != task['task_id'] or e['seq'] != i for i, e in enumerate(events)):
                raise ContractError('RESULT_INCOMPLETE', 'Native events do not match the submitted task')
            value = strict_json_loads((workspace / 'result.json').read_bytes())
            validate('crypto_result', value, manifest=manifest, task=task)
            if value['exit_code'] != proc.returncode:
                raise ContractError('RESULT_INCOMPLETE', 'Native exit status disagrees with final result')
            if value['status'] != 'PROCESSED':
                error = value['error']
                raise ContractError(error['error_code'], error['message'], error['field'])
            return Execution(value, workspace, events, diagnostic)
        except BaseException as error:
            # A live group must retain protected storage for explicit recovery.
            if not isinstance(error, ContractError) or error.code != 'RECOVERY_REQUIRED':
                _remove_task_workspace(workspace)
            raise


class RegistryRunner:
    """One upper-layer API for exact triples across closed native groups."""
    def __init__(self):
        self.runners = [NativeRunner(group) for group in ('baseline', 'aigis', 'kem')]
        from native.ngcc.build_native import binary_path
        from native.ngcc.runner import NgccRunner, registrations
        self.runners.extend(NgccRunner(row) for row, _ in registrations() if binary_path(row).is_file())
        self.manifests = [manifest for runner in self.runners for manifest in runner.manifests]
        self._capabilities = [cap for runner in self.runners for cap in runner._capabilities]

    def execute(self, triple, operation, **kwargs):
        matches = [runner for runner in self.runners if any(
            set(triple) == {'algorithm_id', 'parameter_set_id', 'implementation_id'}
            and all(manifest[name] == value for name, value in triple.items()) for manifest in runner.manifests)]
        if len(matches) != 1:
            raise ContractError('UNKNOWN_IMPLEMENTATION', 'Selection is not an unambiguous registered triple')
        return matches[0].execute(triple, operation, **kwargs)
