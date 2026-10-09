from tortoise import migrations
from tortoise.migrations import operations as ops
from orjson import loads
from tortoise.fields.base import OnDelete
from tortoise.fields.data import JSON_DUMPS
from uuid import uuid4
from tortoise import fields
from tortoise.indexes import Index

class Migration(migrations.Migration):
    dependencies = [('app_system', '0001_initial')]

    initial = False

    operations = [
        ops.CreateModel(
            name='Dataset',
            fields=[
                ('created_by', fields.CharField(null=True, description='创建人', max_length=64)),
                ('created_at', fields.DatetimeField(description='创建时间', auto_now=False, auto_now_add=True)),
                ('updated_by', fields.CharField(null=True, description='更新人', max_length=64)),
                ('updated_at', fields.DatetimeField(description='更新时间', auto_now=True, auto_now_add=False)),
                ('dataset_id', fields.UUIDField(primary_key=True, default=uuid4, unique=True, db_index=True, description='Immutable dataset namespace')),
                ('owner_id', fields.CharField(description='Authenticated control owner', max_length=64)),
                ('state', fields.CharField(default='DRAFT', description='DRAFT or FROZEN only', max_length=16)),
                ('generator_version', fields.CharField(description='Deterministic business generator', max_length=64)),
                ('seed', fields.BigIntField(description='uint32 business seed, never cryptographic randomness')),
                ('currency', fields.CharField(default='CNY', description='Integer fen currency', max_length=3)),
                ('dataset_digest', fields.CharField(null=True, description='SHA256 of exact B05 dataset bytes', max_length=64)),
                ('frozen_bytes', fields.BinaryField(null=True, description='Exact immutable B05 content snapshot')),
            ],
            options={'table': 'biz_pqc_dataset', 'app': 'app_system', 'pk_attr': 'dataset_id'},
            bases=['BaseModel', 'AuditMixin'],
        ),
        ops.CreateModel(
            name='PaymentItem',
            fields=[
                ('id', fields.IntField(generated=True, primary_key=True, unique=True, db_index=True)),
                ('dataset', fields.ForeignKeyField('app_system.Dataset', source_field='dataset_id', description='Dataset content owner', db_constraint=True, to_field='dataset_id', related_name='payment_items', on_delete=OnDelete.RESTRICT)),
                ('payment_id', fields.CharField(description='Unique inside the dataset, reusable in other Runs', max_length=64)),
                ('payer_id', fields.CharField(description='Synthetic payer', max_length=64)),
                ('payee_id', fields.CharField(description='Synthetic recipient', max_length=64)),
                ('amount_fen', fields.BigIntField(description='Strict integer fen 1..10^12')),
                ('currency', fields.CharField(description='CNY', max_length=3)),
                ('purpose', fields.CharField(description='NFC UTF-8 <=256 bytes, service enforces byte bound', max_length=256)),
            ],
            options={'table': 'biz_pqc_payment_item', 'app': 'app_system', 'unique_together': (('dataset', 'payment_id'),), 'pk_attr': 'id'},
            bases=['BaseModel'],
        ),
        ops.CreateModel(
            name='RunMetadata',
            fields=[
                ('created_by', fields.CharField(null=True, description='创建人', max_length=64)),
                ('created_at', fields.DatetimeField(description='创建时间', auto_now=False, auto_now_add=True)),
                ('updated_by', fields.CharField(null=True, description='更新人', max_length=64)),
                ('updated_at', fields.DatetimeField(description='更新时间', auto_now=True, auto_now_add=False)),
                ('run_id', fields.UUIDField(primary_key=True, default=uuid4, unique=True, db_index=True, description='Server-generated experiment namespace')),
                ('dataset', fields.ForeignKeyField('app_system.Dataset', source_field='dataset_id', description='Shared frozen content, never copied by a Run', db_constraint=True, to_field='dataset_id', related_name='runs', on_delete=OnDelete.RESTRICT)),
                ('owner_id', fields.CharField(description='Authenticated experiment owner', max_length=64)),
                ('dataset_digest', fields.CharField(description='Frozen digest bound at initialization', max_length=64)),
                ('state', fields.CharField(default='QUEUED', description='B08 execution state', max_length=32)),
                ('config_snapshot', fields.JSONField(description='Complete immutable P02 RunConfig', encoder=JSON_DUMPS, decoder=loads)),
                ('result_snapshot', fields.JSONField(null=True, description='Final P02 RunResult, P07 worker owns observations', encoder=JSON_DUMPS, decoder=loads)),
            ],
            options={'table': 'biz_pqc_run', 'app': 'app_system', 'indexes': [Index(fields=['owner_id', 'state'])], 'pk_attr': 'run_id'},
            bases=['BaseModel', 'AuditMixin'],
        ),
        ops.CreateModel(
            name='Acceptance',
            fields=[
                ('id', fields.IntField(generated=True, primary_key=True, unique=True, db_index=True)),
                ('run', fields.ForeignKeyField('app_system.RunMetadata', source_field='run_id', description='Run result namespace', db_constraint=True, to_field='run_id', related_name='item_results', on_delete=OnDelete.RESTRICT)),
                ('payment_id', fields.CharField(description='Exactly one canonical result per Run/payment', max_length=64)),
                ('state', fields.CharField(default='PENDING', description='B08 item partition', max_length=16)),
                ('valid', fields.BooleanField(null=True, description='Verification conclusion, null for unconfirmed/unsent')),
                ('reason_code', fields.CharField(null=True, description='Fixed P02 error category', max_length=64)),
                ('payload_digest', fields.CharField(null=True, description='Exact signed payload SHA256, not signature bytes', max_length=64)),
                ('accepted_at', fields.DatetimeField(null=True, description='Time unique instruction was accepted', auto_now=False, auto_now_add=False)),
                ('payment_snapshot', fields.JSONField(null=True, description='Immutable accepted synthetic instruction', encoder=JSON_DUMPS, decoder=loads)),
            ],
            options={'table': 'biz_pqc_acceptance', 'app': 'app_system', 'unique_together': (('run', 'payment_id'),), 'pk_attr': 'id'},
            bases=['BaseModel'],
        ),
        ops.CreateModel(
            name='AttemptRecord',
            fields=[
                ('attempt_id', fields.UUIDField(primary_key=True, default=uuid4, unique=True, db_index=True, description='Separate HTTP Attempt identity')),
                ('run', fields.ForeignKeyField('app_system.RunMetadata', source_field='run_id', description='Run namespace, attempts never add workload items', db_constraint=True, to_field='run_id', related_name='attempts', on_delete=OnDelete.RESTRICT)),
                ('packet_id', fields.UUIDField(description='Packet correlation index')),
                ('request_id', fields.UUIDField(description='Request correlation index')),
                ('state', fields.CharField(description='SENT/CONFIRMED/TRANSPORT_FAILED/UNKNOWN', max_length=32)),
                ('duplicate', fields.BooleanField(default=False, description='Confirmed response contained at least one verified duplicate')),
                ('payment_ids', fields.JSONField(description='1..100 existing Run item identifiers', encoder=JSON_DUMPS, decoder=loads)),
                ('started_at', fields.DatetimeField(description='RFC3339 public observation', auto_now=False, auto_now_add=False)),
                ('ended_at', fields.DatetimeField(null=True, description='null until response/uncertainty finalized', auto_now=False, auto_now_add=False)),
                ('reason_code', fields.CharField(null=True, description='Fixed P02 uncertainty/failure category', max_length=64)),
                ('http_status', fields.IntField(null=True, description='Original transport status')),
                ('response_snapshot', fields.JSONField(null=True, description='Public response decisions only, no credentials', encoder=JSON_DUMPS, decoder=loads)),
            ],
            options={'table': 'biz_pqc_attempt', 'app': 'app_system', 'indexes': [Index(fields=['run', 'packet_id']), Index(fields=['run', 'request_id'])], 'pk_attr': 'attempt_id'},
            bases=['BaseModel'],
        ),
        ops.CreateModel(
            name='RunContextRecord',
            fields=[
                ('id', fields.IntField(generated=True, primary_key=True, unique=True, db_index=True)),
                ('run', fields.OneToOneField('app_system.RunMetadata', source_field='run_id', description='One internally registered context per Run', db_constraint=True, to_field='run_id', related_name='context_record', on_delete=OnDelete.RESTRICT)),
                ('context_snapshot', fields.JSONField(description='Public metadata and controlled references only, no private material', encoder=JSON_DUMPS, decoder=loads)),
            ],
            options={'table': 'biz_pqc_run_context', 'app': 'app_system', 'pk_attr': 'id'},
            bases=['BaseModel'],
        ),
        ops.CreateModel(
            name='RunEventRecord',
            fields=[
                ('id', fields.IntField(generated=True, primary_key=True, unique=True, db_index=True)),
                ('run', fields.ForeignKeyField('app_system.RunMetadata', source_field='run_id', description='Append-only Run observations', db_constraint=True, to_field='run_id', related_name='events', on_delete=OnDelete.RESTRICT)),
                ('seq', fields.BigIntField(description='Monotonic sequence within Run')),
                ('event_snapshot', fields.JSONField(description='Exact public P02 RunEvent', encoder=JSON_DUMPS, decoder=loads)),
            ],
            options={'table': 'biz_pqc_run_event', 'app': 'app_system', 'unique_together': (('run', 'seq'),), 'pk_attr': 'id'},
            bases=['BaseModel'],
        ),
    ]
