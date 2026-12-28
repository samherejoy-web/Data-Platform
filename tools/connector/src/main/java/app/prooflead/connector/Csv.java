package app.prooflead.connector;

import java.io.IOException;
import java.io.Writer;
import java.util.List;

/** Writes CSV in the form of RFC 4180. */
final class Csv {
    private Csv() {}

    static void write(Writer writer, List<String> cells) throws IOException {
        for (int i = 0; i < cells.size(); i++) {
            if (i > 0) {
                writer.write(',');
            }
            String cell = cells.get(i) == null ? "" : cells.get(i);
            // CSV readers ignore an empty line. So one empty cell alone gets quotes.
            boolean alone = cells.size() == 1 && cell.isEmpty();
            if (alone || cell.indexOf(',') >= 0 || cell.indexOf('"') >= 0 || cell.indexOf('\n') >= 0
                    || cell.indexOf('\r') >= 0) {
                writer.write('"');
                writer.write(cell.replace("\"", "\"\""));
                writer.write('"');
            } else {
                writer.write(cell);
            }
        }
        writer.write("\r\n");
    }
}
