"""Post-rebuild checks of migrations 3 and 4: limited to what a rebuild can affect, but still fail closed."""
import sqlite3

import pytest

from accounting.db import _verify_rebuilt_table, migrate


def database():
    connection = sqlite3.connect(":memory:")
    connection.execute("PRAGMA foreign_keys = ON")
    migrate(connection)
    connection.execute("INSERT INTO import_batches(id,scope_id,selected_folder,status) VALUES ('b','default-personal','x','completed')")
    connection.execute(f"INSERT INTO source_documents(id,scope_id,sha256,file_name,original_path,size_bytes,detected_format) "
                       f"VALUES ('d','default-personal','{'a' * 64}','s.csv','x',1,'csv')")
    connection.execute(f"INSERT INTO import_batch_files(id,batch_id,document_id,relative_path,original_path,sha256,status) "
                       f"VALUES ('f','b','d','s.csv','x','{'a' * 64}','parsed')")
    connection.commit()
    return connection


def test_a_consistent_rebuilt_table_passes():
    _verify_rebuilt_table(database(), "source_documents", 3)
    _verify_rebuilt_table(database(), "bank_accounts", 4)


def test_a_dangling_reference_from_a_referencing_table_is_caught():
    connection = database()
    connection.execute("PRAGMA foreign_keys = OFF")
    connection.execute("DELETE FROM source_documents WHERE id = 'd'")  # the batch file now points at a lost document
    with pytest.raises(RuntimeError, match="migration 3 produced 1 foreign-key violations"):
        _verify_rebuilt_table(connection, "source_documents", 3)


def test_a_violation_in_the_rebuilt_table_itself_is_caught():
    connection = database()
    connection.execute("PRAGMA foreign_keys = OFF")
    connection.execute("INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES ('a','no-such-scope','N','n','chequing','CAD')")
    with pytest.raises(RuntimeError, match="migration 4 produced 1 foreign-key violations"):
        _verify_rebuilt_table(connection, "bank_accounts", 4)
