package app.prooflead.connector;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.zip.GZIPInputStream;
import java.util.zip.ZipFile;

/** Reads the result of the connector as the server does. */
final class ZipFiles {
    private ZipFiles() {}

    static List<String> names(Path zip) throws IOException {
        try (ZipFile file = new ZipFile(zip.toFile())) {
            return file.stream().map(entry -> entry.getName()).toList();
        }
    }

    static String manifest(Path zip) throws IOException {
        try (ZipFile file = new ZipFile(zip.toFile());
                InputStream in = file.getInputStream(file.getEntry("manifest.json"))) {
            return new String(in.readAllBytes(), StandardCharsets.UTF_8);
        }
    }

    static String text(Path zip, String part) throws IOException {
        try (ZipFile file = new ZipFile(zip.toFile());
                InputStream in = new GZIPInputStream(file.getInputStream(file.getEntry(part)))) {
            return new String(in.readAllBytes(), StandardCharsets.UTF_8);
        }
    }

    /** All rows of the parts of one folder, without the headers. */
    static List<List<String>> rows(Path zip, String folder) throws IOException {
        List<List<String>> all = new ArrayList<>();
        for (String name : names(zip)) {
            if (name.startsWith(folder + "/")) {
                List<List<String>> part = parse(text(zip, name));
                all.addAll(part.subList(1, part.size()));
            }
        }
        return all;
    }

    static List<List<String>> parse(String csv) {
        List<List<String>> rows = new ArrayList<>();
        List<String> row = new ArrayList<>();
        StringBuilder cell = new StringBuilder();
        boolean quoted = false;
        for (int i = 0; i < csv.length(); i++) {
            char c = csv.charAt(i);
            if (quoted) {
                if (c != '"') {
                    cell.append(c);
                } else if (i + 1 < csv.length() && csv.charAt(i + 1) == '"') {
                    cell.append('"');
                    i++;
                } else {
                    quoted = false;
                }
            } else if (c == '"') {
                quoted = true;
            } else if (c == ',' || c == '\r') {
                row.add(cell.toString());
                cell.setLength(0);
                if (c == '\r') {
                    rows.add(row);
                    row = new ArrayList<>();
                    i++;
                }
            } else {
                cell.append(c);
            }
        }
        return rows;
    }
}
