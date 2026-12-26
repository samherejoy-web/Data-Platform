# ProofLead connector

This tool reads tables from an Access file or from SQL Server. It writes them to one zip file.
You upload that zip file on the import page of ProofLead.

The tool runs on the machine that has the data. It does not send data to ProofLead.

> **Not tested with a real SQL Server.** The tests of the SQL Server part use a small imitation of the driver.
> Before you use the tool for a large export, export one small table and compare the rows with the source.

## What you need

- Java 21 or a newer version.
- The file `connector.jar`.
- Free disk space for two copies of the result.

To make `connector.jar`, use Maven in this folder. The result is `target/connector.jar`.

```
mvn package
```

## Export an Access file

```
java -jar connector.jar access contacts.accdb --out contacts.zip
java -jar connector.jar access contacts.accdb --out contacts.zip --table People --table Companies
```

- Without `--table`, the tool exports all tables.
- The tool reads `.accdb` and `.mdb` files. It does not need Microsoft Access, and it does not change the file.
- Close the file in Access before you start.
- The tool skips a linked table and shows a message. Export it from the database that contains it.
- An encrypted file gives an error. Remove the database password in Access, and try again.
- For an Access 97 file, the tool uses the Windows-1252 character set. We did not test an Access 97 file.
  For a different character set, put `-Dio.github.spannm.jackcess.charset.VERSION_3=NAME` before `-jar`.

## Export from SQL Server

```
java -jar connector.jar sqlserver --host db1 --database Leads --user reader --out leads.zip \
  --table dbo.People dbo.Companies
```

- The tool asks for the password. For a script, put the password in the variable `PL_SOURCE_PASSWORD`.
  The tool does not accept a password as an argument.
- Use a login that can only read. The tool sends only `SELECT` statements, but the login is the real protection.
- `--table` accepts tables and views. The first dot separates the schema from the name.
- The default port is 1433. For a different port, use `--port`. For a named instance, use `--host 'HOST\INSTANCE'`.
- A `.bak` or `.mdf` file needs a SQL Server. Restore it there first.
- If a column has a data mask, the login needs the `UNMASK` permission. Without it, SQL Server gives masked text.

### Certificate errors

The connection is encrypted, and the tool checks the certificate of the server. If the check fails:

1. Ask the server administrator for the certificate of the authority (CA).
2. Put it in a Java trust store with `keytool -importcert`.
3. Put `-Djavax.net.ssl.trustStore=FILE` before `-jar`.

The option `--trust-server-certificate` stops the check. A different machine can then act as the server and get the
password. Use this option only on a network that you trust.

## If the export stops

Run the same command again. The tool continues after the last complete part. One part has 250,000 rows.

- The complete parts are in the folder `OUT.zip.work`. The tool deletes this folder after a successful export.
- If you do not continue, delete this folder. It contains contact data.
- If an Access file changed after the first run, the tool stops with a message. Delete the folder and start again.
- For SQL Server, a complete table is not read again. If the data must be from one moment, delete the folder.
- A SQL Server table or view without a usable key starts again from its first row. A usable key is a primary key or a
  unique index without empty values. Its columns are whole numbers, decimals, text, dates or unique identifiers.
- If rows change during the export, the result can have a mixture of old and new rows.

## The result

The zip file has `manifest.json` and the parts `NAME/00001.csv.gz`. Each part is UTF-8 CSV with a header.

| Source value | Text in the file |
|---|---|
| Number | `1250.5`, without an exponent and without zeros at the end |
| Date, or a date with the time 00:00 | `2026-12-24` |
| Date with a time | `2026-12-24T09:30:00` |
| Yes/No, bit | `true` or `false` |
| Access hyperlink | only the address |
| Empty value | empty |

The tool skips columns without a text form, for example pictures and attachments. It shows a message for each one.
The server accepts a file of 5 GB maximum with 1000 entries maximum. If necessary, export fewer tables in each file.

## Exit codes

`0`: the export is complete. `1`: an error stopped the export. `2`: the command line is not correct.

An error message never contains a row value or the password.

## Libraries

- Jackcess 5.1.0, Apache-2.0
- Microsoft JDBC Driver for SQL Server 13.6.3, MIT

The licence texts are in the jar, in `META-INF/licenses`.
