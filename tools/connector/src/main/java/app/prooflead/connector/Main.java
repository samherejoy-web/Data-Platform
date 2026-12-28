package app.prooflead.connector;

import com.microsoft.sqlserver.jdbc.SQLServerDriver;
import java.io.Console;
import java.io.PrintStream;
import java.sql.Driver;
import java.util.Map;
import java.util.function.Supplier;
import java.util.logging.LogManager;

/** The command. It gives 0 for success, 1 for a failure and 2 for an incorrect command line. */
public final class Main {
    /** The server accepts 1000 entries in a zip file. So a part is not small. */
    private static final int PART_ROWS = 250_000;

    private final Map<String, String> environment;
    private final Supplier<char[]> terminal;
    private final Driver driver;
    private final PrintStream log;
    private final int partRows;

    Main(Map<String, String> environment, Supplier<char[]> terminal, Driver driver, PrintStream log, int partRows) {
        this.environment = environment;
        this.terminal = terminal;
        this.driver = driver;
        this.log = log;
        this.partRows = partRows;
    }

    /** Starts the connector. */
    public static void main(String[] args) {
        // The libraries can write row values to their logs.
        LogManager.getLogManager().reset();
        System.exit(new Main(System.getenv(), Main::askPassword, new SQLServerDriver(), System.err, PART_ROWS)
                .run(args));
    }

    private static char[] askPassword() {
        Console console = System.console();
        return console == null ? null : console.readPassword("SQL Server password: ");
    }

    int run(String... args) {
        if (args.length == 1 && (args[0].equals("--help") || args[0].equals("-h"))) {
            log.print(Arguments.USAGE);
            return 0;
        }
        try {
            Arguments arguments = Arguments.parse(args);
            Exporter.checkOutput(arguments.out());
            try (Source source = open(arguments)) {
                new Exporter(source, arguments.out(), partRows, log).run();
            }
            return 0;
        } catch (UsageException error) {
            log.println(error.getMessage());
            log.println();
            log.print(Arguments.USAGE);
            return 2;
        } catch (ConnectorException error) {
            log.println("Error: " + error.getMessage());
            return 1;
        } catch (Exception | OutOfMemoryError | StackOverflowError error) {
            // The message of an unknown error can contain a row value. So only its type is shown.
            log.println("Error: the connector stopped (" + error.getClass().getSimpleName() + ").");
            return 1;
        }
    }

    private Source open(Arguments arguments) throws ConnectorException {
        return arguments.command().equals("access")
                ? AccessSource.open(arguments.file(), arguments.tables(), log)
                : SqlServerSource.open(driver, arguments, password(), partRows, log);
    }

    private String password() throws ConnectorException {
        String value = environment.get("PL_SOURCE_PASSWORD");
        if (value == null || value.isEmpty()) {
            char[] typed = terminal.get();
            value = typed == null ? "" : new String(typed);
        }
        if (value.isEmpty()) {
            throw new ConnectorException("There is no password. Type it in the terminal, or set PL_SOURCE_PASSWORD.");
        }
        return value;
    }
}
