package app.prooflead.connector;

import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Proxy;
import java.math.BigDecimal;
import java.sql.Connection;
import java.sql.Driver;
import java.sql.DriverPropertyInfo;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.TreeMap;
import java.util.logging.Logger;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * A small JDBC driver with tables in memory. It knows only the statements that the connector sends, and it calculates
 * their WHERE and ORDER BY. It refuses each other statement. It is not SQL Server.
 */
final class FakeSqlServer implements Driver {
    /** One column as sys.columns shows it. */
    record Col(String name, String type, int length, int precision, int scale, String collation, boolean nullable) {
        static Col of(String name, String type) {
            return new Col(name, type, 8, 0, 0, null, false);
        }

        static Col text(String name, String type, int length) {
            return new Col(name, type, length, 0, 0, "Latin1_General_CI_AS", false);
        }
    }

    record Index(boolean primary, List<String> columns) {}

    record FakeTable(String schema, String name, List<Col> columns, List<Index> indexes, List<List<Object>> rows) {}

    private static final Pattern DATA = Pattern.compile(
            "SELECT (?:TOP \\((\\d+)\\) )?(.+?) FROM (\\[(?:[^]]|]])+]\\.\\[(?:[^]]|]])+])(?: WHERE (.+?))?(?: ORDER BY (.+))?");
    private static final Pattern NAME = Pattern.compile("\\[((?:[^]]|]])+)]");

    final List<FakeTable> tables = new ArrayList<>();
    final List<String> statements = new ArrayList<>();
    final List<List<String>> parameters = new ArrayList<>();
    Properties properties;
    String url;
    /** The number of data rows before the connection fails. */
    int failAfter = Integer.MAX_VALUE;
    SQLException failure = new SQLException("person@one.example is in the message", "S0001", 8114);
    SQLException connectFailure;

    private static String unquote(String name) {
        return name.substring(1, name.length() - 1).replace("]]", "]");
    }

    private static List<String> names(String text) {
        List<String> found = new ArrayList<>();
        Matcher matcher = NAME.matcher(text);
        while (matcher.find()) {
            found.add(unquote(matcher.group()));
        }
        return found;
    }

    @SuppressWarnings("unchecked")
    private static <T> T proxy(Class<T> type, InvocationHandler handler) {
        return (T) Proxy.newProxyInstance(type.getClassLoader(), new Class<?>[] {type}, handler);
    }

    @Override public Connection connect(String address, Properties info) throws SQLException {
        url = address;
        properties = info;
        if (connectFailure != null) {
            throw connectFailure;
        }
        return proxy(Connection.class, (self, method, args) -> switch (method.getName()) {
            case "prepareStatement" -> statement((String) args[0]);
            case "close" -> null;
            default -> throw new UnsupportedOperationException(method.getName());
        });
    }

    private PreparedStatement statement(String sql) {
        Map<Integer, Object> values = new TreeMap<>();
        return proxy(PreparedStatement.class, (self, method, args) -> switch (method.getName()) {
            case "setNString", "setInt" -> values.put((Integer) args[0], args[1]);
            case "executeQuery" -> {
                statements.add(sql);
                List<Object> list = List.copyOf(values.values());
                parameters.add(list.stream().map(String::valueOf).toList());
                yield query(sql, list);
            }
            case "close" -> null;
            default -> throw new UnsupportedOperationException(method.getName());
        });
    }

    private ResultSet query(String sql, List<Object> values) throws SQLException {
        List<List<Object>> rows = new ArrayList<>();
        if (sql.contains(" FROM sys.objects ")) {
            for (int i = 0; i < tables.size(); i++) {
                FakeTable table = tables.get(i);
                if (table.schema.equalsIgnoreCase((String) values.get(0))
                        && table.name.equalsIgnoreCase((String) values.get(1))) {
                    rows.add(row(i + 1, table.schema, table.name));
                }
            }
            return result(rows, false);
        }
        if (sql.contains(" FROM sys.columns ")) {
            List<Col> columns = tables.get((Integer) values.getFirst() - 1).columns;
            for (int i = 0; i < columns.size(); i++) {
                Col c = columns.get(i);
                rows.add(row(i + 1, c.name, c.type, c.length, c.precision, c.scale, c.collation, c.nullable));
            }
            return result(rows, false);
        }
        if (sql.contains(" FROM sys.indexes ")) {
            FakeTable table = tables.get((Integer) values.getFirst() - 1);
            for (int i = 0; i < table.indexes.size(); i++) {
                for (String name : table.indexes.get(i).columns) {
                    int id = table.columns.stream().map(Col::name).toList().indexOf(name) + 1;
                    rows.add(row(i + 1, id));
                }
            }
            return result(rows, false);
        }
        return result(data(sql, values), true);
    }

    private static List<Object> row(Object... values) {
        return new ArrayList<>(java.util.Arrays.asList(values));
    }

    private List<List<Object>> data(String sql, List<Object> values) throws SQLException {
        Matcher matcher = DATA.matcher(sql);
        if (!matcher.matches()) {
            throw new SQLException("syntax", "S0001", 102);
        }
        List<String> path = names(matcher.group(3));
        FakeTable table = tables.stream().filter(t -> List.of(t.schema, t.name).equals(path)).findFirst()
                .orElseThrow(() -> new SQLException("object", "S0002", 208));
        List<String> all = table.columns.stream().map(Col::name).toList();
        List<List<Object>> rows = new ArrayList<>(table.rows);
        if (matcher.group(4) != null) {
            rows.removeIf(row -> !new Condition(matcher.group(4), all, row, values).test());
        }
        if (matcher.group(5) != null) {
            Comparator<List<Object>> order = Comparator.comparing(row -> 0);
            for (String name : names(matcher.group(5))) {
                order = order.thenComparing((a, b) -> compare(a.get(all.indexOf(name)), b.get(all.indexOf(name))));
            }
            rows.sort(order);
        }
        List<Integer> selected = names(matcher.group(2)).stream().map(all::indexOf).toList();
        int top = matcher.group(1) == null ? Integer.MAX_VALUE : Integer.parseInt(matcher.group(1));
        return rows.stream().limit(top).map(row -> selected.stream().map(row::get).toList()).map(List::copyOf)
                .toList();
    }

    private static int compare(Object left, Object right) {
        if (left instanceof Number) {
            return new BigDecimal(left.toString()).compareTo(new BigDecimal(right.toString()));
        }
        return left.toString().compareToIgnoreCase(right.toString());
    }

    private ResultSet result(List<List<Object>> rows, boolean data) {
        int[] at = {-1};
        boolean[] wasNull = {false};
        return proxy(ResultSet.class, (self, method, args) -> {
            switch (method.getName()) {
                case "next" -> {
                    if (data && at[0] + 1 < rows.size() && failAfter-- <= 0) {
                        throw failure;
                    }
                    return ++at[0] < rows.size();
                }
                case "wasNull" -> {
                    return wasNull[0];
                }
                case "close" -> {
                    return null;
                }
                default -> { }
            }
            Object value = rows.get(at[0]).get((Integer) args[0] - 1);
            wasNull[0] = value == null;
            return switch (method.getName()) {
                case "getString" -> value == null ? null : value.toString();
                case "getInt" -> value == null ? 0 : value;
                case "getBoolean" -> value != null && (Boolean) value;
                case "getDouble" -> value == null ? 0.0 : value;
                case "getFloat" -> value == null ? 0.0f : value;
                case "getBigDecimal" -> value;
                case "getObject" -> value == null ? null : ((Class<?>) args[1]).cast(value);
                default -> throw new UnsupportedOperationException(method.getName());
            };
        });
    }

    /** Calculates "[a] >= CAST(? AS type) AND (... OR ...)" for one row. */
    private static final class Condition {
        private static final Pattern TOKEN =
                Pattern.compile("\\s*(\\[(?:[^]]|]])+]|AND|OR|>=|>|=|CAST\\(\\?(?: COLLATE \\w+)? AS \\w+(?:\\([\\d, ]+\\))?\\)|\\(|\\))");
        private final List<String> tokens = new ArrayList<>();
        private final List<String> columns;
        private final List<Object> row;
        private final List<Object> values;
        private int at;
        private int value;

        Condition(String text, List<String> columns, List<Object> row, List<Object> values) throws IllegalStateException {
            Matcher matcher = TOKEN.matcher(text);
            int end = 0;
            while (matcher.find()) {
                if (matcher.start() != end) {
                    throw new IllegalStateException("unknown SQL: " + text);
                }
                tokens.add(matcher.group(1));
                end = matcher.end();
            }
            if (end != text.length()) {
                throw new IllegalStateException("unknown SQL: " + text);
            }
            this.columns = columns;
            this.row = row;
            this.values = values;
        }

        boolean test() {
            boolean result = any();
            if (at != tokens.size() || value != values.size()) {
                throw new IllegalStateException("incorrect SQL: " + tokens);
            }
            return result;
        }

        private boolean any() {
            boolean result = all();
            while (at < tokens.size() && tokens.get(at).equals("OR")) {
                at++;
                result |= all();
            }
            return result;
        }

        private boolean all() {
            boolean result = one();
            while (at < tokens.size() && tokens.get(at).equals("AND")) {
                at++;
                result &= one();
            }
            return result;
        }

        private boolean one() {
            if (tokens.get(at).equals("(")) {
                at++;
                boolean result = any();
                at++;
                return result;
            }
            Object left = row.get(columns.indexOf(unquote(tokens.get(at++))));
            String operator = tokens.get(at++);
            at++;
            int order = compare(left, values.get(value++));
            return switch (operator) {
                case ">" -> order > 0;
                case ">=" -> order >= 0;
                default -> order == 0;
            };
        }
    }

    @Override public boolean acceptsURL(String address) {
        return true;
    }

    @Override public DriverPropertyInfo[] getPropertyInfo(String address, Properties info) {
        return new DriverPropertyInfo[0];
    }

    @Override public int getMajorVersion() {
        return 1;
    }

    @Override public int getMinorVersion() {
        return 0;
    }

    @Override public boolean jdbcCompliant() {
        return false;
    }

    @Override public Logger getParentLogger() {
        return Logger.getGlobal();
    }
}
