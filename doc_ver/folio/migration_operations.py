"""Compatibility for two independently shipped author-field migrations.

Both migration names remain valid. Only the missing database column is added;
state is still advanced normally by AddField for each historical branch.
"""
from django.db import migrations


class AddFieldIfMissing(migrations.AddField):
    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        model = to_state.apps.get_model(app_label, self.model_name)
        field = model._meta.get_field(self.name)
        with schema_editor.connection.cursor() as cursor:
            columns = schema_editor.connection.introspection.get_table_description(cursor, model._meta.db_table)
        if field.column not in {column.name for column in columns}:
            super().database_forwards(app_label, schema_editor, from_state, to_state)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        # Either historical branch may own these columns. Keep data on rollback.
        pass
