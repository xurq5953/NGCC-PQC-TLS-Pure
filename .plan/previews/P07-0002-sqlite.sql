-- Read-only ORM DDL preview of reviewed P06 migration, seven biz_pqc tables only. No SQL executed.
CREATE TABLE IF NOT EXISTS "biz_pqc_dataset" (
    "created_by" VARCHAR(64) /* 创建人 */,
    "created_at" TIMESTAMP NOT NULL /* 创建时间 */,
    "updated_by" VARCHAR(64) /* 更新人 */,
    "updated_at" TIMESTAMP NOT NULL /* 更新时间 */,
    "dataset_id" CHAR(36) NOT NULL PRIMARY KEY /* Immutable dataset namespace */,
    "owner_id" VARCHAR(64) NOT NULL /* Authenticated control owner */,
    "state" VARCHAR(16) NOT NULL /* DRAFT or FROZEN only */,
    "generator_version" VARCHAR(64) NOT NULL /* Deterministic business generator */,
    "seed" BIGINT NOT NULL /* uint32 business seed, never cryptographic randomness */,
    "currency" VARCHAR(3) NOT NULL /* Integer fen currency */,
    "dataset_digest" VARCHAR(64) /* SHA256 of exact B05 dataset bytes */,
    "frozen_bytes" BLOB /* Exact immutable B05 content snapshot */
);

CREATE TABLE IF NOT EXISTS "biz_pqc_payment_item" (
    "id" INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
    "payment_id" VARCHAR(64) NOT NULL /* Unique inside the dataset, reusable in other Runs */,
    "payer_id" VARCHAR(64) NOT NULL /* Synthetic payer */,
    "payee_id" VARCHAR(64) NOT NULL /* Synthetic recipient */,
    "amount_fen" BIGINT NOT NULL /* Strict integer fen 1..10^12 */,
    "currency" VARCHAR(3) NOT NULL /* CNY */,
    "purpose" VARCHAR(256) NOT NULL /* NFC UTF-8 <=256 bytes, service enforces byte bound */,
    "dataset_id" CHAR(36) NOT NULL REFERENCES "biz_pqc_dataset" ("dataset_id") ON DELETE RESTRICT /* Dataset content owner */,
    CONSTRAINT "uid_biz_pqc_pay_dataset_40a9f7" UNIQUE ("dataset_id", "payment_id")
);

CREATE TABLE IF NOT EXISTS "biz_pqc_run" (
    "created_by" VARCHAR(64) /* 创建人 */,
    "created_at" TIMESTAMP NOT NULL /* 创建时间 */,
    "updated_by" VARCHAR(64) /* 更新人 */,
    "updated_at" TIMESTAMP NOT NULL /* 更新时间 */,
    "run_id" CHAR(36) NOT NULL PRIMARY KEY /* Server-generated experiment namespace */,
    "owner_id" VARCHAR(64) NOT NULL /* Authenticated experiment owner */,
    "dataset_digest" VARCHAR(64) NOT NULL /* Frozen digest bound at initialization */,
    "state" VARCHAR(32) NOT NULL /* B08 execution state */,
    "config_snapshot" JSON NOT NULL /* Complete immutable P02 RunConfig */,
    "result_snapshot" JSON /* Final P02 RunResult, P07 worker owns observations */,
    "dataset_id" CHAR(36) NOT NULL REFERENCES "biz_pqc_dataset" ("dataset_id") ON DELETE RESTRICT /* Shared frozen content, never copied by a Run */
);

CREATE INDEX IF NOT EXISTS "idx_biz_pqc_run_owner_i_1e365b" ON "biz_pqc_run" ("owner_id", "state");

CREATE TABLE IF NOT EXISTS "biz_pqc_acceptance" (
    "id" INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
    "payment_id" VARCHAR(64) NOT NULL /* Exactly one canonical result per Run\/payment */,
    "state" VARCHAR(16) NOT NULL /* B08 item partition */,
    "valid" INT /* Verification conclusion, null for unconfirmed\/unsent */,
    "reason_code" VARCHAR(64) /* Fixed P02 error category */,
    "payload_digest" VARCHAR(64) /* Exact signed payload SHA256, not signature bytes */,
    "accepted_at" TIMESTAMP /* Time unique instruction was accepted */,
    "payment_snapshot" JSON /* Immutable accepted synthetic instruction */,
    "run_id" CHAR(36) NOT NULL REFERENCES "biz_pqc_run" ("run_id") ON DELETE RESTRICT /* Run result namespace */,
    CONSTRAINT "uid_biz_pqc_acc_run_id_19a588" UNIQUE ("run_id", "payment_id")
);

CREATE TABLE IF NOT EXISTS "biz_pqc_attempt" (
    "attempt_id" CHAR(36) NOT NULL PRIMARY KEY /* Separate HTTP Attempt identity */,
    "packet_id" CHAR(36) NOT NULL /* Packet correlation index */,
    "request_id" CHAR(36) NOT NULL /* Request correlation index */,
    "state" VARCHAR(32) NOT NULL /* SENT\/CONFIRMED\/TRANSPORT_FAILED\/UNKNOWN */,
    "duplicate" INT NOT NULL /* Confirmed response contained at least one verified duplicate */,
    "payment_ids" JSON NOT NULL /* 1..100 existing Run item identifiers */,
    "started_at" TIMESTAMP NOT NULL /* RFC3339 public observation */,
    "ended_at" TIMESTAMP /* null until response\/uncertainty finalized */,
    "reason_code" VARCHAR(64) /* Fixed P02 uncertainty\/failure category */,
    "http_status" INT /* Original transport status */,
    "response_snapshot" JSON /* Public response decisions only, no credentials */,
    "run_id" CHAR(36) NOT NULL REFERENCES "biz_pqc_run" ("run_id") ON DELETE RESTRICT /* Run namespace, attempts never add workload items */
);

CREATE INDEX IF NOT EXISTS "idx_biz_pqc_att_run_id_b5c5c5" ON "biz_pqc_attempt" ("run_id", "packet_id");

CREATE INDEX IF NOT EXISTS "idx_biz_pqc_att_run_id_f634a4" ON "biz_pqc_attempt" ("run_id", "request_id");

CREATE TABLE IF NOT EXISTS "biz_pqc_run_context" (
    "id" INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
    "context_snapshot" JSON NOT NULL /* Public metadata and controlled references only, no private material */,
    "run_id" CHAR(36) NOT NULL UNIQUE REFERENCES "biz_pqc_run" ("run_id") ON DELETE RESTRICT /* One internally registered context per Run */
);

CREATE TABLE IF NOT EXISTS "biz_pqc_run_event" (
    "id" INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
    "seq" BIGINT NOT NULL /* Monotonic sequence within Run */,
    "event_snapshot" JSON NOT NULL /* Exact public P02 RunEvent */,
    "run_id" CHAR(36) NOT NULL REFERENCES "biz_pqc_run" ("run_id") ON DELETE RESTRICT /* Append-only Run observations */,
    CONSTRAINT "uid_biz_pqc_run_run_id_be7e07" UNIQUE ("run_id", "seq")
);
