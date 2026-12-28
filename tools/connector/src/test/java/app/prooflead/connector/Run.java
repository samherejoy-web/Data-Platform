package app.prooflead.connector;

import java.io.ByteArrayOutputStream;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.sql.Driver;
import java.util.Map;

/** One run of the command, with its exit code and all that it printed. */
record Run(int code, String output) {
    static final String PASSWORD = "s3cret-Pa;ss}word";

    static Run of(Driver driver, int partRows, String... args) {
        return with(Map.of("PL_SOURCE_PASSWORD", PASSWORD), driver, partRows, args);
    }

    static Run with(Map<String, String> env, Driver driver, int partRows, String... args) {
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        PrintStream out = new PrintStream(bytes, true, StandardCharsets.UTF_8);
        int code = new Main(env, () -> null, driver, out, partRows).run(args);
        return new Run(code, bytes.toString(StandardCharsets.UTF_8));
    }
}
