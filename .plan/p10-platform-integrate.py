"""Root-only promotion of reviewed P10 platform corrections."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def replace_once(source: str, old: str, new: str) -> str:
    assert source.count(old) == 1, (old[:80], source.count(old))
    return source.replace(old, new, 1)


def save(relative: str, value: str) -> None:
    (ROOT / relative).write_text(value, encoding="utf-8", newline="\n")


gates = (ROOT / ".plan/prep/p10-evidence-reviewed/gates.py").read_text(encoding="utf-8")
gates = replace_once(gates, "any(len(first[str(port)]) != 1 for port in PRESERVED_PORTS)", "any(len(first[str(port)]) < 1 for port in PRESERVED_PORTS)")
gates = replace_once(gates, '    "deploy/phase1",\n', '    "deploy/phase1",\n    "deploy/pqfin-tls",\n')
gates = replace_once(gates, '\n    "deploy/phase1/worker.py",\n', '\n    "deploy/phase1/worker.py",\n    "deploy/pqfin-tls/bank_runtime.py",\n    "deploy/pqfin-tls/nginx.conf.template",\n')
gates = replace_once(gates, '            "deploy/phase1/worker.py",\n', '            "deploy/phase1/worker.py",\n            "deploy/pqfin-tls/bank_runtime.py",\n            "deploy/pqfin-tls/nginx.conf.template",\n')
gates = replace_once(gates, '            with mmap.mmap(fd, 0, access=mmap.ACCESS_READ) as mapped:\n                if _has_private_material(mapped):', '            with mmap.mmap(fd, 0, access=mmap.ACCESS_READ) as mapped:\n                _release_module("package_material")._scan_public_bytes(mapped, name)\n                if _has_private_material(mapped):')
gates = replace_once(gates, '                    with mmap.mmap(fd, 0, access=mmap.ACCESS_READ) as mapped:\n                        if _has_private_material(mapped):', '                    with mmap.mmap(fd, 0, access=mmap.ACCESS_READ) as mapped:\n                        _release_module("package_material")._scan_public_bytes(mapped, arcname)\n                        if _has_private_material(mapped):')
save("deploy/phase1/gates.py", gates)

material = (ROOT / "deploy/phase1/package_material.py").read_text(encoding="utf-8")
material = replace_once(material, '    ("deploy/phase1", "LICENSE"),\n', '    ("deploy/phase1", "LICENSE"),\n    ("deploy/pqfin-tls", "LICENSE"),\n')
material = replace_once(material, '        "deploy/phase1/__init__.py",\n', '        "deploy/phase1/__init__.py",\n        "deploy/pqfin-tls/bank_runtime.py",\n        "deploy/pqfin-tls/nginx.conf.template",\n')
material = replace_once(material, '    rb"\\s*[:=]\\s*[rRuUbBfF]{0,2}', '    rb"(?:\\s*:\\s*[A-Za-z_][A-Za-z0-9_.\\[\\], |]{0,128}\\s*=|\\s*[:=])\\s*[rRuUbBfF]{0,2}')
material = replace_once(material, '_URL_CREDENTIAL = re.compile', '# Public upstream source default only; this fingerprint is forbidden at runtime.\n_PUBLIC_SOURCE_DEFAULT_SHA256 = {\n    "app/core/config.py": "ecfb28f315153d64211eec9c95d1995b038aa195d6784b16ef99c48cd6a655ab",\n}\n_URL_CREDENTIAL = re.compile')
material = replace_once(material, '        if _looks_like_literal_credential(value):\n', '        public_default = _PUBLIC_SOURCE_DEFAULT_SHA256.get(relative)\n        if public_default is not None and hashlib.sha256(value).hexdigest() == public_default:\n            continue\n        if _looks_like_literal_credential(value):\n')
save("deploy/phase1/package_material.py", material)

config = (ROOT / "deploy/phase1/config.py").read_text(encoding="utf-8")
config = replace_once(config, 'import json\n', 'import hashlib\nimport json\n')
config = replace_once(config, '    other_profile = "clean" if paths["profile_id"] == "main" else "main"\n', '    if hashlib.sha256(secret.encode("utf-8")).hexdigest() == "ecfb28f315153d64211eec9c95d1995b038aa195d6784b16ef99c48cd6a655ab":\n        raise RuntimeError("P10 application SECRET_KEY must not use the public upstream source default")\n    other_profile = "clean" if paths["profile_id"] == "main" else "main"\n')
save("deploy/phase1/config.py", config)

notes = (ROOT / "docs/phase1/OFFLINE_AND_PROVENANCE.md").read_text(encoding="utf-8")
notes += "\n源码包保留公开上游框架默认值，仅对 `app/core/config.py` 中该已知公开默认值的精确 SHA-256 设置扫描例外；带类型注解的密钥赋值仍接受扫描。两个 P10 配置各自生成随机 SECRET_KEY，并明确拒绝使用此公开默认值。活动 `.env`、`.env.prod` 和用户上传头像不进入归档。前端行为以 `deploy/phase1/assets.py` 的固定构建参数及已绑定摘要的资源 manifest 为准。\n"
save("docs/phase1/OFFLINE_AND_PROVENANCE.md", notes)
print("P10 reviewed platform/source/secret-scan corrections integrated; formal acceptance pending")
