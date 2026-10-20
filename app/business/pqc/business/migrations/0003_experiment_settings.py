from tortoise import migrations
from tortoise.migrations import operations as ops
from orjson import loads
from tortoise.fields.base import OnDelete
from tortoise.fields.data import JSON_DUMPS
from uuid import uuid4
from tortoise import fields
from tortoise.indexes import Index

class Migration(migrations.Migration):
    dependencies = [('app_system', '0002_pqc_business')]

    initial = False

    operations = [
        ops.CreateModel(
            name='DatasetCreationRequest',
            fields=[
                ('id', fields.IntField(generated=True, primary_key=True, unique=True, db_index=True)),
                ('created_by', fields.CharField(null=True, description='创建人', max_length=64)),
                ('created_at', fields.DatetimeField(description='创建时间', auto_now=False, auto_now_add=True)),
                ('updated_by', fields.CharField(null=True, description='更新人', max_length=64)),
                ('updated_at', fields.DatetimeField(description='更新时间', auto_now=True, auto_now_add=False)),
                ('owner_id', fields.CharField(description='Authenticated batch creator', max_length=64)),
                ('client_request_id', fields.UUIDField(description='Client retry identity')),
                ('request_hash', fields.CharField(description='Canonical request SHA256', max_length=64)),
                ('dataset_ids', fields.JSONField(description='Atomic response identities', encoder=JSON_DUMPS, decoder=loads)),
            ],
            options={'table': 'biz_pqc_dataset_request', 'app': 'app_system', 'unique_together': (('owner_id', 'client_request_id'),), 'pk_attr': 'id'},
            bases=['BaseModel', 'AuditMixin'],
        ),
        ops.CreateModel(
            name='ExperimentAdmission',
            fields=[
                ('control_id', fields.CharField(primary_key=True, unique=True, db_index=True, description='Singleton serial experiment admission gate', max_length=32)),
                ('accepting', fields.BooleanField(default=True, description='Explicit normal stop closes admission before cancelling Groups')),
            ],
            options={'table': 'biz_pqc_experiment_admission', 'app': 'app_system', 'pk_attr': 'control_id'},
            bases=['BaseModel'],
        ),
        ops.CreateModel(
            name='ExperimentGroup',
            fields=[
                ('created_by', fields.CharField(null=True, description='创建人', max_length=64)),
                ('created_at', fields.DatetimeField(description='创建时间', auto_now=False, auto_now_add=True)),
                ('updated_by', fields.CharField(null=True, description='更新人', max_length=64)),
                ('updated_at', fields.DatetimeField(description='更新时间', auto_now=True, auto_now_add=False)),
                ('experiment_id', fields.UUIDField(primary_key=True, default=uuid4, unique=True, db_index=True, description='Persistent experiment identity')),
                ('owner_id', fields.CharField(description='Authenticated experiment owner', max_length=64)),
                ('client_request_id', fields.UUIDField(description='Client retry identity')),
                ('request_hash', fields.CharField(description='Canonical selection and preview hash', max_length=64)),
                ('preview_hash', fields.CharField(description='Validated preview digest', max_length=64)),
                ('control_contract_version', fields.CharField(default='1.1.0', description='Control extension version', max_length=16)),
                ('selection_snapshot', fields.JSONField(description='Immutable normalized selection', encoder=JSON_DUMPS, decoder=loads)),
                ('catalog_snapshot', fields.JSONField(description='Public capability and policy snapshot', encoder=JSON_DUMPS, decoder=loads)),
                ('cancel_requested_at', fields.DatetimeField(null=True, description='Durable cancellation intent', auto_now=False, auto_now_add=False)),
            ],
            options={'table': 'biz_pqc_experiment_group', 'app': 'app_system', 'unique_together': (('owner_id', 'client_request_id'),), 'indexes': [Index(fields=['owner_id', 'created_at'])], 'pk_attr': 'experiment_id'},
            bases=['BaseModel', 'AuditMixin'],
        ),
        ops.CreateModel(
            name='ExperimentCase',
            fields=[
                ('case_id', fields.UUIDField(primary_key=True, default=uuid4, unique=True, db_index=True, description='Immutable combination identity')),
                ('group', fields.ForeignKeyField('app_system.ExperimentGroup', source_field='group_id', description='Owning experiment', db_constraint=True, to_field='experiment_id', related_name='cases', on_delete=OnDelete.RESTRICT)),
                ('dataset', fields.ForeignKeyField('app_system.Dataset', source_field='dataset_id', description='Shared immutable workload', db_constraint=True, to_field='dataset_id', related_name='experiment_cases', on_delete=OnDelete.RESTRICT)),
                ('ordinal', fields.IntField(description='Stable one-based B S K F order')),
                ('combination_hash', fields.CharField(description='Unique canonical combination', max_length=64)),
                ('planned_run_id', fields.UUIDField(unique=True, description='Reserved once, unchanged across recovery')),
                ('run', fields.OneToOneField('app_system.RunMetadata', source_field='run_id', null=True, description='Lazily materialized Run', db_constraint=True, to_field='run_id', related_name='experiment_case', on_delete=OnDelete.RESTRICT)),
                ('phase', fields.CharField(default='PLANNED', description='PLANNED MATERIALIZED READY CANCELLED BLOCKED', max_length=16)),
                ('run_config_snapshot', fields.JSONField(description='Authoritative public RunConfig', encoder=JSON_DUMPS, decoder=loads)),
                ('execution_metadata_snapshot', fields.JSONField(description='Authoritative public experiment inputs and selected leaves', encoder=JSON_DUMPS, decoder=loads)),
                ('materialization_error', fields.JSONField(null=True, description='Preserved conflict diagnostic', encoder=JSON_DUMPS, decoder=loads)),
            ],
            options={'table': 'biz_pqc_experiment_case', 'app': 'app_system', 'unique_together': (('group', 'ordinal'), ('group', 'combination_hash')), 'pk_attr': 'case_id'},
            bases=['BaseModel'],
        ),
        ops.AddField(
            model_name='Dataset',
            name='deleted_at',
            field=fields.DatetimeField(null=True, description='Removed from new selections, history retained', auto_now=False, auto_now_add=False),
        ),
        ops.AddField(
            model_name='Dataset',
            name='display_name',
            field=fields.CharField(null=True, description='Management name, excluded from signed B05 bytes', max_length=128),
        ),
    ]
