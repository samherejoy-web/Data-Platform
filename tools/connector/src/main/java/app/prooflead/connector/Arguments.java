package app.prooflead.connector;

import java.nio.file.InvalidPathException;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** The command line. {@code file} is for Access. {@code host}, {@code port}, {@code database} and {@code user} are for SQL Server. */
record Arguments(String command, Path file, Path out, String host, String port, String database, String user,
        boolean trustCertificate, List<String> tables) {

    static final String USAGE = """
            Use:
              java -jar connector.jar access FILE --out OUT.zip [--table NAME]...
              java -jar connector.jar sqlserver --host H [--port P] --database D --user U --out OUT.zip \
            --table SCHEMA.NAME... [--trust-server-certificate]

            The connector asks for the SQL Server password. It can also read it from PL_SOURCE_PASSWORD.
            """;

    private static final Set<String> SQL_SERVER = Set.of("--out", "--host", "--port", "--database", "--user");

    static Arguments parse(String... args) throws UsageException {
        String command = args.length == 0 ? "" : args[0];
        boolean access = command.equals("access");
        if (!access && !command.equals("sqlserver")) {
            throw new UsageException("The first argument must be access or sqlserver.");
        }
        if (access && (args.length < 2 || args[1].startsWith("--"))) {
            throw new UsageException("Give the Access file after the word access.");
        }
        Set<String> known = access ? Set.of("--out") : SQL_SERVER;
        Map<String, String> values = new HashMap<>();
        List<String> tables = new ArrayList<>();
        boolean trust = false;
        int at = access ? 2 : 1;
        while (at < args.length) {
            String option = args[at++];
            if (option.equals("--table")) {
                if (at == args.length || args[at].startsWith("--")) {
                    throw new UsageException("Give a name after --table.");
                }
                while (at < args.length && !args[at].startsWith("--")) {
                    tables.add(args[at++]);
                }
            } else if (option.equals("--trust-server-certificate") && !access) {
                trust = true;
            } else if (known.contains(option)) {
                if (at == args.length || args[at].startsWith("--")) {
                    throw new UsageException("Give a value after " + option + ".");
                }
                if (values.put(option, args[at++]) != null) {
                    throw new UsageException("Give " + option + " only one time.");
                }
            } else {
                // The text is not in the message, because an operator can type a password here.
                throw new UsageException("The argument at position " + at + " is not known. "
                        + "The connector does not accept a password as an argument.");
            }
        }
        for (String option : access ? List.of("--out") : List.of("--host", "--database", "--user", "--out")) {
            if (values.getOrDefault(option, "").isBlank()) {
                throw new UsageException("Give " + option + ".");
            }
        }
        if (!access) {
            checkSqlServer(values.get("--port"), tables);
        }
        return new Arguments(command, access ? path(args[1]) : null, path(values.get("--out")), values.get("--host"),
                values.get("--port"), values.get("--database"), values.get("--user"), trust, List.copyOf(tables));
    }

    private static void checkSqlServer(String port, List<String> tables) throws UsageException {
        if (port != null && !(port.matches("\\d{1,5}") && Integer.parseInt(port) >= 1
                && Integer.parseInt(port) <= 65535)) {
            throw new UsageException("The port must be a number from 1 to 65535.");
        }
        if (tables.isEmpty()) {
            throw new UsageException("Give one table or more with --table SCHEMA.NAME.");
        }
        for (String table : tables) {
            int dot = table.indexOf('.');
            if (dot < 1 || dot == table.length() - 1) {
                throw new UsageException("Give each table as SCHEMA.NAME, for example dbo.People.");
            }
        }
    }

    private static Path path(String text) throws UsageException {
        try {
            return Path.of(text);
        } catch (InvalidPathException error) {
            throw new UsageException("A file name is not correct.");
        }
    }
}
