package app.prooflead.connector;

import java.io.PrintStream;
import java.math.BigDecimal;
import java.security.cert.CertPathBuilderException;
import java.security.cert.CertificateException;
import java.sql.Connection;
import java.sql.Driver;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.stream.Collectors;
import javax.net.ssl.SSLException;

/** Reads SQL Server. It sends only SELECT statements. */
final class SqlServerSource implements Source {
    private static final String FIND_TABLE = "SELECT o.object_id, s.name, o.name FROM sys.objects o "
            + "JOIN sys.schemas s ON s.schema_id = o.schema_id "
            + "WHERE s.name = ? AND o.name = ? AND o.type IN ('U', 'V')";

    /** A type that a user made has the system_type_id of its base type. A CLR type has no such row. */
    private static final String FIND_COLUMNS = "SELECT c.column_id, c.name, t.name, c.max_length, c.precision, "
            + "c.scale, c.collation_name, c.is_nullable FROM sys.columns c "
            + "LEFT JOIN sys.types t ON t.user_type_id = c.system_type_id WHERE c.object_id = ? ORDER BY c.column_id";

    /** The primary key is first, then the clustered index. An index with a filter does not contain each row. */
    private static final String FIND_KEYS = "SELECT i.index_id, k.column_id FROM sys.indexes i "
            + "JOIN sys.index_columns k ON k.object_id = i.object_id AND k.index_id = i.index_id "
            + "WHERE i.object_id = ? AND i.is_unique = 1 AND i.is_disabled = 0 AND i.has_filter = 0 "
            + "AND k.key_ordinal > 0 ORDER BY i.is_primary_key DESC, i.index_id, k.key_ordinal";

    private static final Set<String> INTEGERS = Set.of("tinyint", "smallint", "int", "bigint");
    private static final Set<String> DECIMALS = Set.of("decimal", "numeric");
    private static final Set<String> TEXTS = Set.of("char", "varchar", "nchar", "nvarchar");
    private static final Set<String> READABLE = Set.of("tinyint", "smallint", "int", "bigint", "decimal", "numeric",
            "money", "smallmoney", "real", "float", "bit", "date", "datetime", "datetime2", "smalldatetime",
            "datetimeoffset", "time", "char", "varchar", "text", "nchar", "nvarchar", "ntext", "xml",
            "uniqueidentifier", "json");

    private record SqlColumn(int id, String name, String type, int length, int precision, int scale,
            String collation, boolean nullable) {

        /** These types keep their full value as text, and SQL Server sorts and compares them in the same way. */
        boolean canBeKey() {
            return !nullable && type != null && (INTEGERS.contains(type) || DECIMALS.contains(type)
                    || type.equals("uniqueidentifier") || type.equals("date")
                    || TEXTS.contains(type) && collation != null && collation.matches("\\w+"));
        }

        /**
         * The parameter gets the exact type of the column. Without this, SQL Server compares a varchar column as
         * nvarchar. The sequence of these two is different in some collations, and then rows are lost.
         */
        String parameter() {
            if (DECIMALS.contains(type)) {
                return "CAST(? AS " + type + "(" + precision + "," + scale + "))";
            }
            if (TEXTS.contains(type)) {
                int characters = type.startsWith("n") ? length / 2 : length;
                return "CAST(? COLLATE " + collation + " AS " + type + "(" + characters + "))";
            }
            return "CAST(? AS " + type + ")";
        }
    }

    private final Connection connection;
    private final String identity;
    private final int pageRows;
    private final List<SourceTable> tables = new ArrayList<>();

    private SqlServerSource(Connection connection, String identity, int pageRows) {
        this.connection = connection;
        this.identity = identity;
        this.pageRows = pageRows;
    }

    static SqlServerSource open(Driver driver, Arguments arguments, String password, int pageRows, PrintStream log)
            throws ConnectorException {
        // Properties are safe for each character. A connection address is not.
        Properties properties = new Properties();
        properties.setProperty("serverName", arguments.host());
        if (arguments.port() != null) {
            properties.setProperty("portNumber", arguments.port());
        }
        properties.setProperty("databaseName", arguments.database());
        properties.setProperty("user", arguments.user());
        properties.setProperty("password", password);
        properties.setProperty("encrypt", "true");
        properties.setProperty("trustServerCertificate", Boolean.toString(arguments.trustCertificate()));
        properties.setProperty("applicationIntent", "ReadOnly");
        properties.setProperty("applicationName", "ProofLead connector");
        if (arguments.trustCertificate()) {
            log.println("Warning: the connector does not check the certificate of the server. "
                    + "Use this option only on a network that you trust.");
        }
        Connection connection;
        try {
            connection = driver.connect("jdbc:sqlserver://", properties);
        } catch (SQLException error) {
            throw connectFailure(error);
        }
        SqlServerSource source = new SqlServerSource(connection, "sqlserver|" + arguments.host() + "|"
                + arguments.port() + "|" + arguments.database(), pageRows);
        try {
            source.select(arguments.tables(), log);
            return source;
        } catch (ConnectorException | RuntimeException error) {
            source.close();
            throw error;
        }
    }

    /** A name in brackets. The character ] becomes ]]. */
    static String quote(String name) {
        return "[" + name.replace("]", "]]") + "]";
    }

    private void select(List<String> names, PrintStream log) throws ConnectorException {
        Set<Integer> known = new HashSet<>();
        for (String name : names) {
            int dot = name.indexOf('.');
            try (PreparedStatement statement = connection.prepareStatement(FIND_TABLE)) {
                statement.setNString(1, name.substring(0, dot));
                statement.setNString(2, name.substring(dot + 1));
                try (ResultSet found = statement.executeQuery()) {
                    if (!found.next()) {
                        throw new ConnectorException("The database has no table or view with the name " + name
                                + ", or the user has no permission to read it.");
                    }
                    int id = found.getInt(1);
                    if (known.add(id)) {
                        SqlTable table = describe(id, found.getString(2), found.getString(3), log);
                        if (table != null) {
                            tables.add(table);
                        }
                    }
                }
            } catch (SQLException error) {
                throw failure(error, "The connector cannot examine " + name);
            }
        }
    }

    private SqlTable describe(int id, String schema, String name, PrintStream log) throws SQLException {
        String title = schema + "." + name;
        Map<Integer, SqlColumn> columns = new LinkedHashMap<>();
        try (PreparedStatement statement = connection.prepareStatement(FIND_COLUMNS)) {
            statement.setInt(1, id);
            try (ResultSet found = statement.executeQuery()) {
                while (found.next()) {
                    SqlColumn column = new SqlColumn(found.getInt(1), found.getString(2), found.getString(3),
                            found.getInt(4), found.getInt(5), found.getInt(6), found.getString(7),
                            found.getBoolean(8));
                    if (column.type() != null && READABLE.contains(column.type())) {
                        columns.put(column.id(), column);
                    } else {
                        log.println(title + ": The column " + column.name()
                                + " has a type without a text form. The connector skips it.");
                    }
                }
            }
        }
        if (columns.isEmpty()) {
            return null;
        }
        List<SqlColumn> key = key(id, columns);
        if (key.isEmpty()) {
            log.println(title + " has no key that the connector can use. "
                    + "If the export stops, the next run reads it from the first row.");
        }
        return new SqlTable(title, quote(schema) + "." + quote(name), List.copyOf(columns.values()), key);
    }

    private List<SqlColumn> key(int id, Map<Integer, SqlColumn> columns) throws SQLException {
        Map<Integer, List<SqlColumn>> indexes = new LinkedHashMap<>();
        try (PreparedStatement statement = connection.prepareStatement(FIND_KEYS)) {
            statement.setInt(1, id);
            try (ResultSet found = statement.executeQuery()) {
                while (found.next()) {
                    indexes.computeIfAbsent(found.getInt(1), index -> new ArrayList<>())
                            .add(columns.get(found.getInt(2)));
                }
            }
        }
        return indexes.values().stream()
                .filter(index -> index.stream().allMatch(column -> column != null && column.canBeKey()))
                .findFirst().orElse(List.of());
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
        try {
            connection.close();
        } catch (SQLException error) {
            // The connector changes no data, so nothing is lost.
        }
    }

    private static ConnectorException connectFailure(SQLException error) {
        for (Throwable cause = error; cause != null; cause = cause.getCause()) {
            if (cause instanceof CertificateException || cause instanceof CertPathBuilderException
                    || cause instanceof SSLException) {
                return new ConnectorException("The connector cannot make a safe connection, because the certificate "
                        + "of the server failed its check. Ask the server administrator. The README has more data.");
            }
        }
        return switch (error.getErrorCode()) {
            case 18456 -> new ConnectorException("The server refused the user name or the password (error 18456).");
            case 4060 -> new ConnectorException("The user cannot open this database (error 4060).");
            default -> new ConnectorException("The connector cannot connect to the server (error "
                    + error.getErrorCode() + ", state " + error.getSQLState() + "). Examine the host, the port, "
                    + "the firewall and the certificate of the server.");
        };
    }

    /** The text of an SQL error can contain a row value. So the message has only the numbers. */
    private static ConnectorException failure(SQLException error, String message) {
        String reason = error.getErrorCode() == 229 ? ". The user has no SELECT permission" : "";
        return new ConnectorException(message + reason + " (error " + error.getErrorCode() + ", state "
                + error.getSQLState() + "). Run the same command again to continue.");
    }

    private static String text(ResultSet row, int position, String type) throws SQLException {
        return switch (type) {
            case "decimal", "numeric", "money", "smallmoney" -> {
                BigDecimal value = row.getBigDecimal(position);
                yield value == null ? null : Values.number(value);
            }
            case "float" -> {
                double value = row.getDouble(position);
                yield row.wasNull() ? null : Values.number(value);
            }
            case "real" -> {
                float value = row.getFloat(position);
                yield row.wasNull() ? null : Values.number(value);
            }
            case "bit" -> {
                boolean value = row.getBoolean(position);
                yield row.wasNull() ? null : Boolean.toString(value);
            }
            case "date" -> {
                LocalDate value = row.getObject(position, LocalDate.class);
                yield value == null ? null : value.toString();
            }
            case "datetime", "datetime2", "smalldatetime" -> {
                LocalDateTime value = row.getObject(position, LocalDateTime.class);
                yield value == null ? null : Values.dateTime(value);
            }
            case "datetimeoffset" -> {
                OffsetDateTime value = row.getObject(position, OffsetDateTime.class);
                yield value == null ? null : DateTimeFormatter.ISO_OFFSET_DATE_TIME.format(value);
            }
            default -> row.getString(position);
        };
    }

    private final class SqlTable implements SourceTable {
        private final String name;
        private final String quoted;
        private final List<SqlColumn> source;
        private final List<SqlColumn> key;

        SqlTable(String name, String quoted, List<SqlColumn> source, List<SqlColumn> key) {
            this.name = name;
            this.quoted = quoted;
            this.source = source;
            this.key = key;
        }

        @Override
        public String name() {
            return name;
        }

        @Override
        public List<Column> columns() {
            return source.stream().map(column -> new Column(column.name(), column.type())).toList();
        }

        @Override
        public String layout() {
            return source + "|" + key;
        }

        @Override
        public boolean canContinue() {
            return !key.isEmpty();
        }

        @Override
        public RowStream rows(long done, List<String> lastKey) {
            return new Pages(lastKey);
        }

        private String statement(boolean first) {
            String columns = source.stream().map(column -> quote(column.name())).collect(Collectors.joining(", "));
            if (key.isEmpty()) {
                return "SELECT " + columns + " FROM " + quoted;
            }
            return "SELECT TOP (" + pageRows + ") " + columns + " FROM " + quoted
                    + (first ? "" : " WHERE " + after())
                    + " ORDER BY " + key.stream().map(column -> quote(column.name())).collect(Collectors.joining(", "));
        }

        /** The rows after the last key. The first comparison lets SQL Server use the index. */
        private String after() {
            List<String> choices = new ArrayList<>();
            StringBuilder equal = new StringBuilder();
            for (SqlColumn column : key) {
                choices.add(equal + quote(column.name()) + " > " + column.parameter());
                equal.append(quote(column.name())).append(" = ").append(column.parameter()).append(" AND ");
            }
            if (key.size() == 1) {
                return choices.getFirst();
            }
            for (int i = 1; i < choices.size(); i++) {
                choices.set(i, "(" + choices.get(i) + ")");
            }
            SqlColumn first = key.getFirst();
            return quote(first.name()) + " >= " + first.parameter() + " AND (" + String.join(" OR ", choices) + ")";
        }

        private void setParameters(PreparedStatement statement, List<String> last) throws SQLException {
            int position = 1;
            if (key.size() > 1) {
                statement.setNString(position++, last.getFirst());
            }
            for (int i = 0; i < key.size(); i++) {
                for (int j = 0; j <= i; j++) {
                    statement.setNString(position++, last.get(j));
                }
            }
        }

        /** Reads one key range after the other. Without a key, it reads all rows with one statement. */
        private final class Pages implements RowStream {
            private List<String> last;
            private PreparedStatement statement;
            private ResultSet rows;
            private int inPage;
            private long count;

            Pages(List<String> last) {
                this.last = last;
            }

            @Override
            public SourceRow next() throws ConnectorException {
                try {
                    if (rows == null) {
                        start();
                    }
                    if (!rows.next()) {
                        if (key.isEmpty() || inPage < pageRows) {
                            return null;
                        }
                        close();
                        start();
                        if (!rows.next()) {
                            return null;
                        }
                    }
                    inPage++;
                    count++;
                    Map<Integer, String> byId = new HashMap<>();
                    List<String> values = new ArrayList<>(source.size());
                    for (int i = 0; i < source.size(); i++) {
                        String value = text(rows, i + 1, source.get(i).type());
                        values.add(value);
                        byId.put(source.get(i).id(), value);
                    }
                    last = key.isEmpty() ? null : key.stream().map(column -> byId.get(column.id())).toList();
                    return new SourceRow(values, last);
                } catch (SQLException error) {
                    throw failure(error, "The connector cannot read " + name + " after " + count
                            + " rows of this run");
                }
            }

            private void start() throws SQLException {
                statement = connection.prepareStatement(statement(last == null));
                if (last != null) {
                    setParameters(statement, last);
                }
                rows = statement.executeQuery();
                inPage = 0;
            }

            @Override
            public void close() {
                try {
                    if (rows != null) {
                        rows.close();
                    }
                    if (statement != null) {
                        statement.close();
                    }
                } catch (SQLException error) {
                    // The rows before this point are complete.
                }
            }
        }
    }
}
