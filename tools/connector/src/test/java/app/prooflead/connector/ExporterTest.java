package app.prooflead.connector;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import io.github.spannm.jackcess.ColumnBuilder;
import io.github.spannm.jackcess.DataType;
import io.github.spannm.jackcess.Database;
import io.github.spannm.jackcess.Database.FileFormat;
import io.github.spannm.jackcess.DatabaseBuilder;
import io.github.spannm.jackcess.Table;
import io.github.spannm.jackcess.TableBuilder;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.FileTime;
import java.nio.file.attribute.PosixFilePermissions;
import java.util.ArrayList;
import java.util.List;
import java.util.stream.IntStream;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class ExporterTest {
    @TempDir Path dir;
    private final ByteArrayOutputStream bytes = new ByteArrayOutputStream();
    private final PrintStream log = new PrintStream(bytes, true, StandardCharsets.UTF_8);

    /** A source in memory. It stops after a number of rows, and it records where each read starts. */
    private static final class Memory implements Source {
        final List<SourceTable> tables = new ArrayList<>();
        final List<Long> starts = new ArrayList<>();
        String identity = "memory";
        int stopAfter = Integer.MAX_VALUE;

        Memory table(String name, boolean canContinue, List<String> columns, List<List<String>> rows) {
            tables.add(new SourceTable() {
                @Override public String name() {
                    return name;
                }

                @Override public List<Column> columns() {
                    return columns.stream().map(column -> new Column(column, "TEXT")).toList();
                }

                @Override public String layout() {
                    return columns.toString();
                }

                @Override public boolean canContinue() {
                    return canContinue;
                }

                @Override public RowStream rows(long done, List<String> lastKey) {
                    starts.add(done);
                    return new RowStream() {
                        int next = (int) done;

                        @Override public SourceRow next() {
                            if (next >= stopAfter) {
                                throw new IllegalStateException("person@one.example");
                            }
                            return next < rows.size() ? new SourceRow(rows.get(next++), List.of("" + next)) : null;
                        }

                        @Override public void close() {}
                    };
                }
            });
            return this;
        }

        @Override public String identity() {
            return identity;
        }

        @Override public List<SourceTable> tables() {
            return tables;
        }

        @Override public void close() {}
    }

    private static List<List<String>> numbers(int count) {
        return IntStream.rangeClosed(1, count).mapToObj(n -> List.of("" + n, "name " + n)).toList();
    }

    private void export(Source source, Path out) throws ConnectorException {
        new Exporter(source, out, 10, log).run();
    }

    @Test
    void aTableBecomesPartsWithAHeaderInEach() throws Exception {
        Path out = dir.resolve("a.zip");
        export(new Memory().table("dbo.People", true, List.of("id", "name"), numbers(20)), out);
        assertEquals(List.of("manifest.json", "dbo.People/00001.csv.gz", "dbo.People/00002.csv.gz"),
                ZipFiles.names(out));
        assertTrue(ZipFiles.text(out, "dbo.People/00002.csv.gz").startsWith("id,name\r\n11,name 11\r\n"));
        assertEquals(numbers(20), ZipFiles.rows(out, "dbo.People"));
        assertTrue(ZipFiles.manifest(out).contains("\"rows\": 20"));
    }

    @Test
    void aRestartContinuesAfterTheLastCompletePart() throws Exception {
        Path out = dir.resolve("a.zip");
        Memory first = new Memory().table("Done", true, List.of("a", "b"), numbers(5))
                .table("Big", true, List.of("a", "b"), numbers(35));
        first.stopAfter = 27;
        assertThrows(IllegalStateException.class, () -> export(first, out));
        assertFalse(Files.exists(out));
        Path part = dir.resolve("a.zip.work/t2/00001.csv.gz");
        FileTime old = FileTime.fromMillis(1000);
        Files.setLastModifiedTime(part, old);

        Memory second = new Memory().table("Done", true, List.of("a", "b"), numbers(5))
                .table("Big", true, List.of("a", "b"), numbers(35));
        second.stopAfter = 30;
        assertThrows(IllegalStateException.class, () -> export(second, out));
        assertEquals(old, Files.getLastModifiedTime(part));
        second.stopAfter = Integer.MAX_VALUE;
        export(second, out);

        assertEquals(List.of(20L, 30L), second.starts);
        assertEquals(numbers(35), ZipFiles.rows(out, "Big"));
        assertEquals(numbers(5), ZipFiles.rows(out, "Done"));
        assertTrue(bytes.toString(StandardCharsets.UTF_8).contains("Big: continue after part 3 (30 rows)"));
        assertFalse(Files.exists(dir.resolve("a.zip.work")));
    }

    @Test
    void aTableWithoutAKeyStartsAgain() throws Exception {
        Path out = dir.resolve("a.zip");
        Memory source = new Memory().table("View", false, List.of("a", "b"), numbers(25));
        source.stopAfter = 15;
        assertThrows(IllegalStateException.class, () -> export(source, out));
        source.stopAfter = Integer.MAX_VALUE;
        export(source, out);
        assertEquals(List.of(0L, 0L), source.starts);
        assertEquals(numbers(25), ZipFiles.rows(out, "View"));
    }

    @Test
    void aTableWithNewColumnsStartsAgain() throws Exception {
        Path out = dir.resolve("a.zip");
        Memory source = new Memory().table("T", true, List.of("a", "b"), numbers(25));
        source.stopAfter = 15;
        assertThrows(IllegalStateException.class, () -> export(source, out));
        export(new Memory().table("T", true, List.of("a", "c"), numbers(25)), out);
        assertEquals(numbers(25), ZipFiles.rows(out, "T"));
    }

    @Test
    void aDifferentSourceDoesNotUseTheOldParts() throws Exception {
        Path out = dir.resolve("a.zip");
        Memory source = new Memory().table("T", true, List.of("a", "b"), numbers(25));
        source.stopAfter = 15;
        assertThrows(IllegalStateException.class, () -> export(source, out));
        source.identity = "other";
        ConnectorException error = assertThrows(ConnectorException.class, () -> export(source, out));
        assertTrue(error.getMessage().contains("a.zip.work"), error.getMessage());
    }

    @Test
    void anExistingResultIsNotReplaced() throws Exception {
        Path out = Files.writeString(dir.resolve("a.zip"), "keep");
        assertThrows(ConnectorException.class,
                () -> export(new Memory().table("T", true, List.of("a", "b"), numbers(1)), out));
        assertEquals("keep", Files.readString(out));
    }

    @Test
    void tableNamesBecomeSafeAndDifferentFolders() throws Exception {
        Path out = dir.resolve("a.zip");
        Memory source = new Memory();
        for (String name : List.of("../../x", "a/b", "A\\B", "..", "Zoë \"1\"")) {
            source.table(name, true, List.of("a", "b"), numbers(1));
        }
        export(source, out);
        assertEquals(List.of("manifest.json", "_.._x/00001.csv.gz", "a_b/00001.csv.gz", "A_B_2/00001.csv.gz",
                "_/00001.csv.gz", "Zoë _1_/00001.csv.gz"), ZipFiles.names(out));
        assertTrue(ZipFiles.manifest(out).contains("{\"name\": \"A\\\\B\", \"parts\": [\"A_B_2/00001.csv.gz\"]"));
        assertTrue(ZipFiles.manifest(out).contains("\"name\": \"Zoë \\\"1\\\"\""));
    }

    @Test
    void anEmptyCellInOneColumnDoesNotMakeAnEmptyLine() throws Exception {
        Path out = dir.resolve("a.zip");
        List<String> empty = new ArrayList<>();
        empty.add(null);
        export(new Memory().table("T", true, List.of("a"), List.of(List.of("x"), empty)), out);
        assertEquals("a\r\nx\r\n\"\"\r\n", ZipFiles.text(out, "T/00001.csv.gz"));
    }

    @Test
    void onlyTheOwnerCanReadTheFiles() throws Exception {
        Path out = dir.resolve("a.zip");
        Memory source = new Memory().table("T", true, List.of("a", "b"), numbers(25));
        source.stopAfter = 15;
        assertThrows(IllegalStateException.class, () -> export(source, out));
        assertEquals("rwx------",
                PosixFilePermissions.toString(Files.getPosixFilePermissions(dir.resolve("a.zip.work"))));
        source.stopAfter = Integer.MAX_VALUE;
        export(source, out);
        assertEquals("rw-------", PosixFilePermissions.toString(Files.getPosixFilePermissions(out)));
    }

    @Test
    void anAccessFileContinuesAtTheCorrectRow() throws Exception {
        Path file = dir.resolve("a.accdb");
        try (Database db = DatabaseBuilder.newDatabase(file).withFileFormat(FileFormat.V2010).create()) {
            Table table = new TableBuilder("T").addColumn(new ColumnBuilder("A", DataType.LONG)).toTable(db);
            for (int i = 0; i < 50; i++) {
                table.addRow(i);
            }
            table.deleteRow(table.getNextRow());
        }
        Path out = dir.resolve("a.zip");
        try (Source source = AccessSource.open(file, List.of(), log)) {
            assertThrows(IllegalStateException.class, () -> export(stopping(source, 25), out));
        }
        try (Source source = AccessSource.open(file, List.of(), log)) {
            export(source, out);
        }
        assertEquals(IntStream.range(1, 50).mapToObj(n -> List.of("" + n)).toList(), ZipFiles.rows(out, "T"));
        assertTrue(bytes.toString(StandardCharsets.UTF_8).contains("T: continue after part 2 (20 rows)"));
    }

    private static Source stopping(Source source, int after) throws ConnectorException {
        Memory memory = new Memory();
        memory.identity = source.identity();
        SourceTable table = source.tables().getFirst();
        memory.tables.add(new SourceTable() {
            @Override public String name() {
                return table.name();
            }

            @Override public List<Column> columns() {
                return table.columns();
            }

            @Override public String layout() {
                return table.layout();
            }

            @Override public boolean canContinue() {
                return table.canContinue();
            }

            @Override public RowStream rows(long done, List<String> lastKey) throws ConnectorException {
                RowStream rows = table.rows(done, lastKey);
                return new RowStream() {
                    int count;

                    @Override public SourceRow next() throws ConnectorException {
                        if (count++ == after) {
                            throw new IllegalStateException("stop");
                        }
                        return rows.next();
                    }

                    @Override public void close() throws ConnectorException {
                        rows.close();
                    }
                };
            }
        });
        return memory;
    }
}
