package app.prooflead.connector;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import io.github.spannm.jackcess.ColumnBuilder;
import io.github.spannm.jackcess.DataType;
import io.github.spannm.jackcess.Database;
import io.github.spannm.jackcess.Database.FileFormat;
import io.github.spannm.jackcess.DatabaseBuilder;
import io.github.spannm.jackcess.Table;
import io.github.spannm.jackcess.TableBuilder;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.math.BigDecimal;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class AccessTest {
    @TempDir Path dir;

    private Path people(FileFormat format, String name) throws IOException {
        Path file = dir.resolve(name);
        try (Database db = DatabaseBuilder.newDatabase(file).withFileFormat(format).create()) {
            Table table = new TableBuilder("People")
                    .addColumn(new ColumnBuilder("ID", DataType.LONG))
                    .addColumn(new ColumnBuilder("Full Name", DataType.TEXT))
                    .addColumn(new ColumnBuilder("Notes", DataType.MEMO))
                    .addColumn(new ColumnBuilder("Joined", DataType.SHORT_DATE_TIME))
                    .addColumn(new ColumnBuilder("Salary", DataType.MONEY))
                    .addColumn(new ColumnBuilder("Rate", DataType.NUMERIC).withPrecision(18).withScale(6))
                    .addColumn(new ColumnBuilder("Phone", DataType.DOUBLE))
                    .addColumn(new ColumnBuilder("Active", DataType.BOOLEAN))
                    .addColumn(new ColumnBuilder("Site", DataType.MEMO).withHyperlink(true))
                    .addColumn(new ColumnBuilder("Photo", DataType.OLE))
                    .toTable(db);
            table.addRow(1, "Zoë Müller", "line 1\r\nline \"2\", end", LocalDateTime.of(2026, 12, 24, 0, 0),
                    new BigDecimal("1250.50"), new BigDecimal("0.125000"), 2025550143.0, true,
                    "Zoe#https://www.linkedin.com/in/zoe#", new byte[] {1, 2});
            table.addRow(2, "अनिता शर्मा 😀", "", LocalDateTime.of(2026, 1, 2, 3, 4, 5),
                    new BigDecimal("-3"), new BigDecimal("1000"), 1.5, false, "plain.example", null);
            table.addRow(3, null, null, null, null, null, null, null, null, null);
        }
        return file;
    }

    @Test
    void bothFormatsGiveTheSameCorrectRows() throws IOException {
        Path oldFile = people(FileFormat.V2000, "old.mdb");
        Path newFile = people(FileFormat.V2010, "new.accdb");
        Path oldZip = dir.resolve("old.zip");
        Path newZip = dir.resolve("new.zip");

        assertEquals(0, Run.of(null, 100, "access", oldFile.toString(), "--out", oldZip.toString()).code());
        Run run = Run.of(null, 100, "access", newFile.toString(), "--out", newZip.toString());

        assertEquals(0, run.code(), run.output());
        assertEquals(List.of("manifest.json", "People/00001.csv.gz"), ZipFiles.names(newZip));
        String text = ZipFiles.text(newZip, "People/00001.csv.gz");
        assertEquals(ZipFiles.text(oldZip, "People/00001.csv.gz"), text);
        assertEquals(List.of(
                List.of("ID", "Full Name", "Notes", "Joined", "Salary", "Rate", "Phone", "Active", "Site"),
                List.of("1", "Zoë Müller", "line 1\r\nline \"2\", end", "2026-12-24", "1250.5", "0.125",
                        "2025550143", "true", "https://www.linkedin.com/in/zoe"),
                List.of("2", "अनिता शर्मा 😀", "", "2026-01-02T03:04:05", "-3", "1000", "1.5", "false",
                        "plain.example"),
                List.of("3", "", "", "", "", "", "", "false", "")), ZipFiles.parse(text));
        assertEquals("{\"format\": 1, \"tables\": [{\"name\": \"People\", \"parts\": [\"People/00001.csv.gz\"], "
                + "\"rows\": 3, \"columns\": [{\"name\": \"ID\", \"type\": \"LONG\"}, "
                + "{\"name\": \"Full Name\", \"type\": \"TEXT\"}, {\"name\": \"Notes\", \"type\": \"MEMO\"}, "
                + "{\"name\": \"Joined\", \"type\": \"SHORT_DATE_TIME\"}, {\"name\": \"Salary\", \"type\": \"MONEY\"}, "
                + "{\"name\": \"Rate\", \"type\": \"NUMERIC\"}, {\"name\": \"Phone\", \"type\": \"DOUBLE\"}, "
                + "{\"name\": \"Active\", \"type\": \"BOOLEAN\"}, {\"name\": \"Site\", \"type\": \"MEMO\"}]}]}",
                ZipFiles.manifest(newZip));
        assertTrue(run.output().contains("The column Photo has the type OLE"), run.output());
        assertFalse(Files.exists(dir.resolve("new.zip.work")));
    }

    @Test
    void theSourceFileDoesNotChange() throws IOException {
        Path file = people(FileFormat.V2010, "a.accdb");
        byte[] before = Files.readAllBytes(file);
        Run.of(null, 100, "access", file.toString(), "--out", dir.resolve("a.zip").toString());
        assertArrayEquals(before, Files.readAllBytes(file));
    }

    @Test
    void aLinkedTableIsSkippedWithAMessage() throws IOException {
        Path file = people(FileFormat.V2010, "a.accdb");
        try (Database db = DatabaseBuilder.newDatabase(file).open()) {
            db.createLinkedTable("Far", dir.resolve("absent.accdb").toString(), "People");
        }
        Path zip = dir.resolve("a.zip");
        Run run = Run.of(null, 100, "access", file.toString(), "--out", zip.toString());
        assertEquals(0, run.code(), run.output());
        assertTrue(run.output().contains("Far is a linked table"), run.output());
        assertEquals(List.of("manifest.json", "People/00001.csv.gz"), ZipFiles.names(zip));

        Run only = Run.of(null, 100, "access", file.toString(), "--out", dir.resolve("b.zip").toString(),
                "--table", "Far");
        assertEquals(1, only.code());
        assertTrue(only.output().contains("no table to export"), only.output());
    }

    @Test
    void anEncryptedFileGivesAClearError() throws IOException {
        for (FileFormat format : List.of(FileFormat.V2000, FileFormat.V2010)) {
            Path file = people(format, "locked-" + format + ".db");
            // Offset 62 holds the encryption key in the two formats. A key that is not 0 means "encrypted".
            try (RandomAccessFile raw = new RandomAccessFile(file.toFile(), "rw")) {
                raw.seek(62);
                int value = raw.read();
                raw.seek(62);
                raw.write(value ^ 0x5A);
            }
            Run run = Run.of(null, 100, "access", file.toString(), "--out", dir.resolve("l.zip").toString());
            assertEquals(1, run.code());
            assertTrue(run.output().contains("The Access file is encrypted"), run.output());
            assertFalse(Files.exists(dir.resolve("l.zip")));
        }
    }

    @Test
    void aFileThatIsNotAccessGivesAClearError() throws IOException {
        Path file = Files.writeString(dir.resolve("a.mdb"), "person@one.example\n".repeat(500));
        Run run = Run.of(null, 100, "access", file.toString(), "--out", dir.resolve("a.zip").toString());
        assertEquals(1, run.code());
        assertTrue(run.output().contains("is not an Access file"), run.output());
        assertFalse(run.output().contains("one.example"), run.output());

        Run absent = Run.of(null, 100, "access", dir.resolve("no.mdb").toString(), "--out",
                dir.resolve("a.zip").toString());
        assertEquals(1, absent.code());
        assertTrue(absent.output().contains("cannot find or read"), absent.output());
    }

    @Test
    void onlyTheSelectedTablesAreRead() throws IOException {
        Path file = dir.resolve("a.accdb");
        try (Database db = DatabaseBuilder.newDatabase(file).withFileFormat(FileFormat.V2010).create()) {
            for (String name : List.of("One", "Two", "Three", "~TMPCLP1")) {
                new TableBuilder(name).addColumn(new ColumnBuilder("A", DataType.TEXT)).toTable(db);
            }
        }
        Path zip = dir.resolve("a.zip");
        assertEquals(0, Run.of(null, 100, "access", file.toString(), "--out", zip.toString(),
                "--table", "three", "--table", "One").code());
        assertEquals(List.of("manifest.json", "Three/00001.csv.gz", "One/00001.csv.gz"), ZipFiles.names(zip));
        assertEquals("A\r\n", ZipFiles.text(zip, "One/00001.csv.gz"));

        Path all = dir.resolve("all.zip");
        assertEquals(0, Run.of(null, 100, "access", file.toString(), "--out", all.toString()).code());
        assertEquals(Set.of("manifest.json", "One/00001.csv.gz", "Two/00001.csv.gz", "Three/00001.csv.gz"),
                Set.copyOf(ZipFiles.names(all)));

        Run run = Run.of(null, 100, "access", file.toString(), "--out", dir.resolve("b.zip").toString(),
                "--table", "Four");
        assertEquals(1, run.code());
        assertTrue(run.output().contains("no table with the name Four"), run.output());
    }
}
