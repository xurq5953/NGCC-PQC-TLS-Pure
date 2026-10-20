# PQFIN contract 1.0.0

The single JSON Schema entry is `schema.json`. It preserves the twelve core 1.0.0
objects and adds the explicit experiment control extension 1.1.0. All examples
are bare JSON instances; packet signatures are syntax fixtures and do not
establish cryptographic success. P03/P04 produce genuine runtime capabilities.

Use the production entry from the repository root:

```sh
python -B -m tools.contracts.validate payment_packet contracts/v1/examples/payment_packet.json
python -B -m tools.contracts.assemble_schema --check
python -B tools/contracts/generate_types.py --check
python -B -m tools.contracts.freeze --check
python -B tools/planctl.py verify P02
```

These contract tools use only the Python standard library. The registered
P02-G06 command additionally uses the P01-frozen Linux Node and existing
frontend TypeScript compiler. It runs actual positive/negative type checks
and the same boundary fixtures in Python and TypeScript, without installing
dependencies or writing test source files.

`generated/models.py` and `generated/contracts.ts` are generated structure
views. `generated/boundary.ts` and `tools/contracts/boundary.py` preserve the
FastSoy control wrapper and raw bank HTTP behavior. Runtime validators also
enforce semantic constraints that structural types cannot represent.
Generation failures, unknown schema keywords and unclosed references fail
validation. `contract.lock.json` records the public contract file digests;
runtime availability records are separate.

`INTERFACES.md` assigns B01–B11 assertions and future implementation owners.
`control-api-map.json` labels every endpoint as a future target in this stage.
The immutable VerifiedInstruction/VerifiedPacket classes are internal values;
HTTP JSON cannot construct them. P05 alone calls the private mint helpers
after real native verification and registered-context checks.

The ASCII and Chinese `vectors/` directories include raw payload/dataset
bytes, hex, SHA256 and offsets. They are independently constructed, then
compared with the reference encoder; future C parsing tests reuse them.

To regenerate this reviewed control extension, use `just --justfile tests/experiments/Justfile generate` in the bound runtime. The source `define_experiments.py` generates only the new experiment fragment; `generate_types` also maintains the frontend mirrors. `--check` verifies both copies.

The existing core regeneration chain starts with `tools.contracts.define_common`,
`tools.contracts.define_crypto`, `tools.contracts.assemble_schema`,
`tools/contracts/generate_types.py`, and `tools.contracts.freeze` in order.
Only the main Agent merges capability/business fragments. After P02 PASS,
a shape/encoding change requires a new explicit version and affected Plan
revalidation; a new build report must not silently edit this contract.
