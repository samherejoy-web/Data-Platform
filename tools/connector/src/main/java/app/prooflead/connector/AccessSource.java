package app.prooflead.connector;

import io.github.spannm.jackcess.Cursor;
import io.github.spannm.jackcess.DataType;
import io.github.spannm.jackcess.Database;
import io.github.spannm.jackcess.DatabaseBuilder;
import io.github.spannm.jackcess.DateTimeType;
import io.github.spannm.jackcess.Row;
import io.github.spannm.jackcess.Table;
import io.github.spannm.jackcess.TableMetaData;
import io.github.spannm.jackcess.impl.UnsupportedCodecException;
import java.io.IOException;
import java.io.PrintStream;
import java.math.BigDecimal;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.EnumSet;
import java.util.List;
import java.util.Set;

/** Reads an Access file with Jackcess. It opens the file for reading only. */
final class AccessSource implements Source {
    /** Access 97 text has no Unicode. Java uses UTF-8 as its default, and that is not correct for these files. */
    private static final String ACCESS_97_CHARSET = Database.CHARSET_PROPERTY_PREFIX + "VERSION_3";

    private static final Set<DataType> TEXT_TYPES = EnumSet.of(DataType.BOOLEAN, DataType.BYTE, DataType.INT,
            DataType.LONG, DataType.MONEY, DataType.FLOAT, DataType.DOUBLE, DataType.SHORT_DATE_TIME, DataType.TEXT,
            DataType.MEMO, DataType.GUID, DataType.NUMERIC, DataType.BIG_INT, DataType.EXT_DATE_TIME);

    private final Database database;
    private final String identity;
    private final List<SourceTable> tables = new ArrayList<>();

    private AccessSource(Database database, String identity) {
        this.database = database;
        this.identity = identity;
    }

    static AccessSource open(Path file, List<String> names, PrintStream log) throws ConnectorException {
        if (!Files.isRegularFile(file) || !Files.isReadable(file)) {
            throw new ConnectorException("The connector cannot find or read the Access file.");
        }
        if (System.getProperty(ACCESS_97_CHARSET) == null) {
            System.setProperty(ACCESS_97_CHARSET, "windows-1252");
        }
        Database database = null;
        try {
            // The size and the time show if the file changed between two runs.
            String identity = "access|" + file.toRealPath() + "|" + Files.size(file) + "|"
                    + Files.getLastModifiedTime(file).toMillis();
            database = DatabaseBuilder.newDatabase(file).withReadOnly(true).open();
            database.setDateTimeType(DateTimeType.LOCAL_DATE_TIME);
            AccessSource source = new AccessSource(database, identity);
            source.select(names, log);
            return source;
        } catch (IOException | RuntimeException error) {
            closeQuietly(database);
            throw failure(error, "The file is not an Access file, or it has damage.");
        } catch (ConnectorException error) {
            closeQuietly(database);
            throw error;
        }
    }

    private void select(List<String> names, PrintStream log) throws IOException, ConnectorException {
        List<TableMetaData> found = new ArrayList<>();
        if (names.isEmpty()) {
            // Access gives a name that starts with ~ to a table that a user deleted.
            database.newTableMetaDataStream().filter(table -> !table.isSystem() && !table.getName().startsWith("~"))
                    .forEach(found::add);
        }
        for (String name : names) {
            TableMetaData table = database.getTableMetaData(name);
            if (table == null || table.isSystem()) {
                throw new ConnectorException("The file has no table with the name " + name + ".");
            }
            if (found.stream().noneMatch(other -> other.getName().equals(table.getName()))) {
                found.add(table);
            }
        }
        for (TableMetaData table : found) {
            if (table.isLinked()) {
                log.println(table.getName() + " is a linked table. Its rows are in a different database. "
                        + "The connector skips it. Export it from that database.");
                continue;
            }
            Table open = table.open(database);
            List<io.github.spannm.jackcess.Column> columns = new ArrayList<>();
            for (io.github.spannm.jackcess.Column column : open.getColumns()) {
                if (TEXT_TYPES.contains(column.getType())) {
                    columns.add(column);
                } else {
                    log.println(table.getName() + ": The column " + column.getName() + " has the type "
                            + column.getType() + ". The connector skips it.");
                }
            }
            if (!columns.isEmpty()) {
                tables.add(new AccessTable(open, columns));
            }
        }
    }

    @Override
    public String identity() {
        return identity;
    }

    @Override
    public List<SourceTable> tables() {
        return tables;
    }

    @Override
    public void close() {
        closeQuietly(database);
    }

    private static void closeQuietly(Database database) {
        if (database != null) {
            try {
                database.close();
            } catch (IOException error) {
                // The file is open for reading only, so no data is lost.
            }
        }
    }

    private static ConnectorException failure(Exception error, String message) {
        for (Throwable cause = error; cause != null; cause = cause.getCause()) {
            if (cause instanceof UnsupportedCodecException) {
                return new ConnectorException("The Access file is encrypted. "
                        + "Open it in Access, remove the database password, and save it. Then try again.");
            }
        }
        return new ConnectorException(message + " (" + error.getClass().getSimpleName() + ")");
    }

    private static String text(io.github.spannm.jackcess.Column column, Object value) {
        return switch (value) {
            case null -> null;
            case BigDecimal number -> Values.number(number);
            case Double number -> Values.number(number.doubleValue());
            case Float number -> Values.number(number.floatValue());
            case LocalDateTime time -> Values.dateTime(time);
            case String text when column.isHyperlink() -> address(text);
            default -> value.toString();
        };
    }

    /** Access keeps a hyperlink as "text#address#place#tip". The address is the useful value. */
    private static String address(String link) {
        String[] pieces = link.split("#", -1);
        if (pieces.length < 2 || pieces[1].isEmpty()) {
            return pieces[0];
        }
        return pieces.length > 2 && !pieces[2].isEmpty() ? pieces[1] + "#" + pieces[2] : pieces[1];
    }

    private record AccessTable(Table table, List<io.github.spannm.jackcess.Column> source) implements SourceTable {
        @Override
        public String name() {
            return table.getName();
        }

        @Override
        public List<Column> columns() {
            return source.stream().map(column -> new Column(column.getName(), column.getType().name())).toList();
        }

        @Override
        public String layout() {
            return columns().toString();
        }

        /** The rows of a file that did not change always have the same sequence. */
        @Override
        public boolean canContinue() {
            return true;
        }

        @Override
        public RowStream rows(long done, List<String> lastKey) throws ConnectorException {
            Set<String> names = Set.copyOf(source.stream().map(io.github.spannm.jackcess.Column::getName).toList());
            Cursor cursor;
            try {
                cursor = table.newCursor().toCursor();
                for (long i = 0; i < done; i++) {
                    if (!cursor.moveToNextRow()) {
                        throw new ConnectorException("The table " + name() + " has fewer rows than before.");
                    }
                }
            } catch (IOException | RuntimeException error) {
                throw failure(error, "The connector cannot read the table " + name() + ".");
            }
            return new RowStream() {
                private long count = done;

                @Override
                public SourceRow next() throws ConnectorException {
                    try {
                        Row row = cursor.getNextRow(names);
                        if (row == null) {
                            return null;
                        }
                        count++;
                        List<String> values = new ArrayList<>(source.size());
                        for (io.github.spannm.jackcess.Column column : source) {
                            values.add(text(column, row.get(column.getName())));
                        }
                        return new SourceRow(values, null);
                    } catch (IOException | RuntimeException error) {
                        throw failure(error, "The connector cannot read the table " + name() + " after row " + count
                                + ". The file can have damage. Use \"Compact and Repair\" in Access.");
                    }
                }

                @Override
                public void close() {
                    // The database closes the file.
                }
            };
        }
    }
}
