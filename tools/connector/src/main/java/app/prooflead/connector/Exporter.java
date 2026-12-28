package app.prooflead.connector;

import java.io.BufferedOutputStream;
import java.io.BufferedWriter;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.io.OutputStreamWriter;
import java.io.PrintStream;
import java.io.Writer;
import java.nio.channels.Channels;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.channels.OverlappingFileLockException;
import java.nio.charset.StandardCharsets;
import java.nio.file.FileSystems;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.FileAttribute;
import java.nio.file.attribute.PosixFilePermissions;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Properties;
import java.util.Set;
import java.util.stream.Stream;
import java.util.zip.Deflater;
import java.util.zip.GZIPOutputStream;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

/**
 * Writes the tables as compressed parts in a work folder, and then puts the parts in one zip file. After each complete
 * part it saves its position, so the next run can continue there.
 */
final class Exporter {
    /** The limits of the server, for the messages at the end. */
    private static final int ZIP_ENTRIES = 1000;
    private static final long ZIP_BYTES = 5L << 30;

    private record Done(SourceTable table, String directory, int parts, long rows) {}

    private final Source source;
    private final Path out;
    private final Path work;
    private final int partRows;
    private final PrintStream log;
    private final Properties state = new Properties();

    Exporter(Source source, Path out, int partRows, PrintStream log) {
        this.source = source;
        this.out = out.toAbsolutePath();
        this.work = this.out.resolveSibling(this.out.getFileName() + ".work");
        this.partRows = partRows;
        this.log = log;
    }

    static void checkOutput(Path out) throws ConnectorException {
        Path full = out.toAbsolutePath();
        if (full.getFileName() == null || !Files.isDirectory(full.getParent())) {
            throw new ConnectorException("The folder for the --out file does not exist.");
        }
        if (Files.exists(full)) {
            throw new ConnectorException("The --out file exists. Use a different name, or move the old file.");
        }
    }

    void run() throws ConnectorException {
        checkOutput(out);
        if (source.tables().isEmpty()) {
            throw new ConnectorException("The source has no table to export.");
        }
        try {
            if (!Files.isDirectory(work)) {
                Files.createDirectory(work, privateTo("rwx------"));
            }
            try (FileChannel channel = FileChannel.open(work.resolve("lock"), StandardOpenOption.CREATE,
                    StandardOpenOption.WRITE)) {
                lock(channel);
                load();
                List<Done> tables = new ArrayList<>();
                for (SourceTable table : source.tables()) {
                    tables.add(export(table));
                }
                zip(tables);
            }
            delete();
        } catch (IOException error) {
            throw new ConnectorException("The connector cannot write its files (" + error.getClass().getSimpleName()
                    + "). Examine the free disk space and the permissions of the folder of the --out file. "
                    + "Then run the same command again to continue.");
        }
    }

    /** The lock ends when the channel closes. */
    private static void lock(FileChannel channel) throws IOException, ConnectorException {
        FileLock lock;
        try {
            lock = channel.tryLock();
        } catch (OverlappingFileLockException error) {
            lock = null;
        }
        if (lock == null) {
            throw new ConnectorException("A different run of the connector writes the same --out file.");
        }
    }

    private void load() throws IOException, ConnectorException {
        Path file = work.resolve("state.properties");
        if (Files.exists(file)) {
            try (InputStream in = Files.newInputStream(file)) {
                state.load(in);
            }
            if (!source.identity().equals(state.getProperty("source"))) {
                throw new ConnectorException("The folder " + work.getFileName() + " has parts of a different source, "
                        + "or the source file changed. Delete this folder, or use a different --out name.");
            }
            log.println("The connector continues an earlier run. To start again, delete the folder "
                    + work.getFileName() + ".");
        } else {
            state.setProperty("source", source.identity());
            state.setProperty("tables", "0");
        }
    }

    /** The new file replaces the old one in one step. So a crash never leaves half a state. */
    private void save() throws IOException {
        Path file = work.resolve("state.new");
        try (FileChannel channel = create(file); OutputStream stream = Channels.newOutputStream(channel)) {
            state.store(stream, null);
            channel.force(true);
        }
        Files.move(file, work.resolve("state.properties"), StandardCopyOption.REPLACE_EXISTING,
                StandardCopyOption.ATOMIC_MOVE);
    }

    /** Gives the state prefix of the table, for example "t2". It is also the name of its folder. */
    private String directory(SourceTable table) throws IOException {
        int count = Integer.parseInt(state.getProperty("tables"));
        for (int i = 1; i <= count; i++) {
            if (table.name().equals(state.getProperty("t" + i + ".name"))) {
                return "t" + i;
            }
        }
        String directory = "t" + (count + 1);
        state.setProperty("tables", Integer.toString(count + 1));
        state.setProperty(directory + ".name", table.name());
        reset(directory, table);
        return directory;
    }

    private void reset(String directory, SourceTable table) throws IOException {
        state.setProperty(directory + ".layout", table.layout());
        state.setProperty(directory + ".done", "false");
        position(directory, 0, 0, List.of());
        save();
    }

    private void position(String directory, int parts, long rows, List<String> key) {
        state.setProperty(directory + ".parts", Integer.toString(parts));
        state.setProperty(directory + ".rows", Long.toString(rows));
        state.setProperty(directory + ".key", Integer.toString(key.size()));
        for (int i = 0; i < key.size(); i++) {
            state.setProperty(directory + ".key." + i, key.get(i));
        }
    }

    private boolean usable(String directory, SourceTable table) {
        boolean done = Boolean.parseBoolean(state.getProperty(directory + ".done"));
        int parts = Integer.parseInt(state.getProperty(directory + ".parts"));
        for (int part = 1; part <= parts; part++) {
            if (!Files.exists(work.resolve(directory).resolve(partName(part)))) {
                return false;
            }
        }
        return table.layout().equals(state.getProperty(directory + ".layout")) && (done || table.canContinue());
    }

    private Done export(SourceTable table) throws IOException, ConnectorException {
        String directory = directory(table);
        if (!usable(directory, table)) {
            reset(directory, table);
        }
        int parts = Integer.parseInt(state.getProperty(directory + ".parts"));
        long rows = Long.parseLong(state.getProperty(directory + ".rows"));
        if (Boolean.parseBoolean(state.getProperty(directory + ".done"))) {
            log.println(table.name() + ": complete from an earlier run (" + rows + " rows)");
            return new Done(table, directory, parts, rows);
        }
        List<String> key = null;
        if (parts > 0) {
            log.println(table.name() + ": continue after part " + parts + " (" + rows + " rows)");
            key = new ArrayList<>();
            for (int i = 0; i < Integer.parseInt(state.getProperty(directory + ".key")); i++) {
                key.add(state.getProperty(directory + ".key." + i));
            }
        }
        Files.createDirectories(work.resolve(directory));
        try (RowStream stream = table.rows(rows, key)) {
            SourceRow next = stream.next();
            // An empty table has one part with only the header.
            while (next != null || parts == 0) {
                Path file = work.resolve("part.new");
                List<String> last = List.of();
                boolean full;
                try (FileChannel channel = create(file); Writer writer = compressed(channel)) {
                    Csv.write(writer, table.columns().stream().map(Column::name).toList());
                    int count = 0;
                    while (next != null && count < partRows) {
                        Csv.write(writer, next.values());
                        last = next.key() == null ? List.of() : next.key();
                        rows++;
                        count++;
                        // The row after a full part is read later. If that read fails, this part is safe.
                        next = count < partRows ? stream.next() : null;
                    }
                    full = count == partRows;
                }
                parts++;
                force(file);
                Files.move(file, work.resolve(directory).resolve(partName(parts)),
                        StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
                position(directory, parts, rows, last);
                save();
                log.println(table.name() + ": part " + parts + " is complete (" + rows + " rows)");
                next = full ? stream.next() : null;
            }
        }
        state.setProperty(directory + ".done", "true");
        save();
        return new Done(table, directory, parts, rows);
    }

    private static Writer compressed(FileChannel channel) throws IOException {
        return new BufferedWriter(new OutputStreamWriter(new GZIPOutputStream(
                Channels.newOutputStream(channel), 1 << 16), StandardCharsets.UTF_8), 1 << 16);
    }

    private static String partName(int part) {
        return String.format(Locale.ROOT, "%05d.csv.gz", part);
    }

    private void zip(List<Done> tables) throws IOException {
        Path file = work.resolve("zip.new");
        int entries = 1;
        try (FileChannel channel = create(file);
                ZipOutputStream zip = new ZipOutputStream(new BufferedOutputStream(
                        Channels.newOutputStream(channel), 1 << 16), StandardCharsets.UTF_8)) {
            // The parts are compressed already.
            zip.setLevel(Deflater.NO_COMPRESSION);
            List<String> folders = folders(tables);
            zip.putNextEntry(new ZipEntry("manifest.json"));
            zip.write(manifest(tables, folders).getBytes(StandardCharsets.UTF_8));
            zip.closeEntry();
            for (int i = 0; i < tables.size(); i++) {
                for (int part = 1; part <= tables.get(i).parts(); part++) {
                    zip.putNextEntry(new ZipEntry(folders.get(i) + "/" + partName(part)));
                    Files.copy(work.resolve(tables.get(i).directory()).resolve(partName(part)), zip);
                    zip.closeEntry();
                    entries++;
                }
            }
        }
        force(file);
        Files.move(file, out, StandardCopyOption.ATOMIC_MOVE);
        log.println("The export is complete. Tables: " + tables.size() + ". Rows: "
                + tables.stream().mapToLong(Done::rows).sum() + ".");
        if (entries > ZIP_ENTRIES || Files.size(out) > ZIP_BYTES) {
            log.println("Warning: this file is too large for the ProofLead server. "
                    + "The limit is 5 GB and 1000 entries. Export fewer tables in each file.");
        }
    }

    /** One safe folder name for each table. Names that differ only in case get a number, because of Windows. */
    private static List<String> folders(List<Done> tables) {
        Set<String> used = new HashSet<>();
        List<String> folders = new ArrayList<>();
        for (Done done : tables) {
            String safe = done.table().name().replaceAll("[\\\\/:*?\"<>|\\p{Cntrl}]", "_")
                    .replaceAll("^[. ]+|[. ]+$", "");
            safe = safe.isEmpty() ? "_" : safe;
            String folder = safe;
            for (int i = 2; !used.add(folder.toLowerCase(Locale.ROOT)); i++) {
                folder = safe + "_" + i;
            }
            folders.add(folder);
        }
        return folders;
    }

    private static String manifest(List<Done> tables, List<String> folders) {
        List<String> items = new ArrayList<>();
        for (int i = 0; i < tables.size(); i++) {
            Done done = tables.get(i);
            List<String> parts = new ArrayList<>();
            for (int part = 1; part <= done.parts(); part++) {
                parts.add(json(folders.get(i) + "/" + partName(part)));
            }
            List<String> columns = done.table().columns().stream()
                    .map(column -> "{\"name\": " + json(column.name()) + ", \"type\": " + json(column.type()) + "}")
                    .toList();
            items.add("{\"name\": " + json(done.table().name()) + ", \"parts\": [" + String.join(", ", parts)
                    + "], \"rows\": " + done.rows() + ", \"columns\": [" + String.join(", ", columns) + "]}");
        }
        return "{\"format\": 1, \"tables\": [" + String.join(", ", items) + "]}";
    }

    private static String json(String text) {
        StringBuilder result = new StringBuilder("\"");
        for (char c : text.toCharArray()) {
            if (c == '"' || c == '\\') {
                result.append('\\').append(c);
            } else if (c < 0x20) {
                result.append(String.format(Locale.ROOT, "\\u%04x", (int) c));
            } else {
                result.append(c);
            }
        }
        return result.append('"').toString();
    }

    /** Only the current user can read the files, because they contain contact data. */
    private static FileAttribute<?>[] privateTo(String permissions) {
        return FileSystems.getDefault().supportedFileAttributeViews().contains("posix")
                ? new FileAttribute<?>[] {
                    PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString(permissions))}
                : new FileAttribute<?>[0];
    }

    private static FileChannel create(Path file) throws IOException {
        Files.deleteIfExists(file);
        return FileChannel.open(file, Set.of(StandardOpenOption.CREATE_NEW, StandardOpenOption.WRITE),
                privateTo("rw-------"));
    }

    private static void force(Path file) throws IOException {
        try (FileChannel channel = FileChannel.open(file, StandardOpenOption.WRITE)) {
            channel.force(true);
        }
    }

    private void delete() throws IOException {
        try (Stream<Path> files = Files.walk(work)) {
            for (Path file : files.sorted(Comparator.reverseOrder()).toList()) {
                Files.delete(file);
            }
        }
    }
}
