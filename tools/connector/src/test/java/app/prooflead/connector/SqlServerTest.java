package app.prooflead.connector;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import app.prooflead.connector.FakeSqlServer.Col;
import app.prooflead.connector.FakeSqlServer.FakeTable;
import app.prooflead.connector.FakeSqlServer.Index;
import com.microsoft.sqlserver.jdbc.SQLServerDriver;
import java.math.BigDecimal;
import java.net.ServerSocket;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.cert.CertificateException;
import java.sql.SQLException;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.Random;
import java.util.stream.IntStream;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class SqlServerTest {
    @TempDir Path dir;
    private final FakeSqlServer server = new FakeSqlServer();
    private Path out;

    @BeforeEach
    void output() {
        out = dir.resolve("a.zip");
    }

    private Run run(String... tables) {
        List<String> args = new ArrayList<>(List.of("sqlserver", "--host", "db.example", "--database", "Leads",
                "--user", "reader", "--out", out.toString(), "--table"));
        args.addAll(List.of(tables));
        return Run.of(server, 10, args.toArray(String[]::new));
    }

    private void people(int count) {
        List<List<Object>> rows = new ArrayList<>();
        IntStream.rangeClosed(1, count).forEach(n -> rows.add(List.of(n * 3L, "name " + n)));
        Collections.shuffle(rows, new Random(1));
        server.tables.add(new FakeTable("dbo", "People",
                List.of(Col.of("id", "bigint"), Col.text("name", "nvarchar", 200)),
                List.of(new Index(true, List.of("id"))), rows));
    }

    private static List<List<String>> expected(int count) {
        return IntStream.rangeClosed(1, count).mapToObj(n -> List.of("" + n * 3, "name " + n)).toList();
    }

    private List<String> dataStatements() {
        return server.statements.stream().filter(sql -> !sql.contains("FROM sys.")).toList();
    }

    @Test
    void theConnectionIsEncryptedCheckedAndReadOnly() {
        people(1);
        Run run = run("dbo.People");
        assertEquals(0, run.code(), run.output());
        assertEquals("jdbc:sqlserver://", server.url);
        assertEquals("true", server.properties.getProperty("encrypt"));
        assertEquals("false", server.properties.getProperty("trustServerCertificate"));
        assertEquals("ReadOnly", server.properties.getProperty("applicationIntent"));
        assertEquals("db.example", server.properties.getProperty("serverName"));
        assertEquals("Leads", server.properties.getProperty("databaseName"));
        assertEquals("reader", server.properties.getProperty("user"));
        assertEquals(Run.PASSWORD, server.properties.getProperty("password"));
        assertFalse(server.properties.containsKey("portNumber"));
        assertFalse(run.output().contains(Run.PASSWORD));
    }

    @Test
    void theOperatorMustAskToTrustAnUncheckedCertificate() {
        people(1);
        Run run = Run.of(server, 10, "sqlserver", "--host", "h", "--port", "1444", "--database", "d", "--user", "u",
                "--trust-server-certificate", "--out", out.toString(), "--table", "dbo.People");
        assertEquals(0, run.code(), run.output());
        assertEquals("true", server.properties.getProperty("encrypt"));
        assertEquals("true", server.properties.getProperty("trustServerCertificate"));
        assertEquals("1444", server.properties.getProperty("portNumber"));
        assertTrue(run.output().contains("does not check the certificate"), run.output());
    }

    @Test
    void aLargeTableIsReadInKeyRangesWithOnlySelect() throws Exception {
        people(25);
        Run run = run("dbo.People");
        assertEquals(0, run.code(), run.output());
        assertEquals(expected(25), ZipFiles.rows(out, "dbo.People"));
        assertEquals(List.of("manifest.json", "dbo.People/00001.csv.gz", "dbo.People/00002.csv.gz",
                "dbo.People/00003.csv.gz"), ZipFiles.names(out));
        String next = "SELECT TOP (10) [id], [name] FROM [dbo].[People] WHERE [id] > CAST(? AS bigint) ORDER BY [id]";
        assertEquals(List.of("SELECT TOP (10) [id], [name] FROM [dbo].[People] ORDER BY [id]", next, next),
                dataStatements());
        assertTrue(server.statements.stream().allMatch(sql -> sql.startsWith("SELECT ")
                && !sql.contains(";") && !sql.matches("(?i).*\\b(into|insert|update|delete|exec|merge|drop)\\b.*")));
    }

    @Test
    void namesAreQuotedAlsoWithABracket() throws Exception {
        server.tables.add(new FakeTable("we]ird", "a]; DROP TABLE x--.b",
                List.of(Col.of("i]d", "int"), Col.text("full name", "varchar", 50)),
                List.of(new Index(true, List.of("i]d"))), List.of(List.of(1, "x"))));
        Run run = run("we]ird.a]; DROP TABLE x--.b");
        assertEquals(0, run.code(), run.output());
        assertEquals(List.of("SELECT TOP (10) [i]]d], [full name] FROM [we]]ird].[a]]; DROP TABLE x--.b] "
                + "ORDER BY [i]]d]"), dataStatements());
        assertTrue(server.parameters.getFirst().contains("a]; DROP TABLE x--.b"));
        assertEquals("[ab]]]]c]", SqlServerSource.quote("ab]]c"));
    }

    @Test
    void aKeyWithMoreThanOneColumnLosesNoRow() throws Exception {
        List<List<Object>> rows = new ArrayList<>();
        for (String country : List.of("DE", "in", "US")) {
            for (int a = 0; a < 3; a++) {
                for (int b = 0; b < 5; b++) {
                    rows.add(List.of(new BigDecimal(a + ".50"), country, b));
                }
            }
        }
        Collections.shuffle(rows, new Random(2));
        server.tables.add(new FakeTable("dbo", "T", List.of(new Col("a", "decimal", 9, 10, 2, null, false),
                Col.text("c", "nvarchar", 4), Col.of("b", "int")),
                List.of(new Index(true, List.of("c", "a", "b"))), rows));
        Run run = run("dbo.T");
        assertEquals(0, run.code(), run.output());
        List<List<String>> result = ZipFiles.rows(out, "dbo.T");
        assertEquals(45, result.size());
        assertEquals(45, result.stream().distinct().count());
        String c = "CAST(? COLLATE Latin1_General_CI_AS AS nvarchar(2))";
        assertEquals("SELECT TOP (10) [a], [c], [b] FROM [dbo].[T] WHERE [c] >= " + c + " AND ([c] > " + c
                + " OR ([c] = " + c + " AND [a] > CAST(? AS decimal(10,2))) OR ([c] = " + c
                + " AND [a] = CAST(? AS decimal(10,2)) AND [b] > CAST(? AS int))) ORDER BY [c], [a], [b]",
                dataStatements().get(1));
    }

    @Test
    void aRestartContinuesAfterTheLastCompletePart() throws Exception {
        people(35);
        server.failAfter = 27;
        Run first = run("dbo.People");
        assertEquals(1, first.code());
        assertFalse(first.output().contains("one.example"), first.output());
        assertTrue(first.output().contains("error 8114"), first.output());
        assertTrue(first.output().contains("Run the same command again"), first.output());
        assertFalse(Files.exists(out));

        server.failAfter = Integer.MAX_VALUE;
        server.statements.clear();
        server.parameters.clear();
        Run second = run("dbo.People");
        assertEquals(0, second.code(), second.output());
        assertEquals(expected(35), ZipFiles.rows(out, "dbo.People"));
        assertEquals(2, dataStatements().size());
        assertTrue(server.parameters.contains(List.of("60")));
        assertTrue(second.output().contains("continue after part 2"), second.output());
    }

    @Test
    void aViewWithoutAKeyIsReadInOneStatement() throws Exception {
        List<List<Object>> rows = new ArrayList<>();
        IntStream.rangeClosed(1, 25).forEach(n -> rows.add(List.of(n)));
        // A key column that can be null or that has the type float is not a safe key.
        server.tables.add(new FakeTable("dbo", "V", List.of(new Col("n", "int", 4, 10, 0, null, true)),
                List.of(new Index(false, List.of("n"))), rows));
        Run run = run("dbo.V");
        assertEquals(0, run.code(), run.output());
        assertEquals(List.of("SELECT [n] FROM [dbo].[V]"), dataStatements());
        assertEquals(25, ZipFiles.rows(out, "dbo.V").size());
        assertEquals(4, ZipFiles.names(out).size());
        assertTrue(run.output().contains("has no key"), run.output());
    }

    @Test
    void eachTypeHasTheSameTextFormAsAnAccessFile() throws Exception {
        List<Col> columns = List.of(Col.of("id", "int"), Col.of("on", "bit"), Col.of("day", "date"),
                Col.of("time", "datetime2"), Col.of("zone", "datetimeoffset"), Col.of("pay", "money"),
                Col.of("real", "real"), Col.of("float", "float"), Col.of("key", "uniqueidentifier"),
                Col.of("photo", "varbinary"), Col.of("place", null), Col.text("text", "varchar", -1));
        List<Object> values = List.of(1, true, LocalDate.of(2026, 12, 24), LocalDateTime.of(2026, 12, 24, 9, 30),
                OffsetDateTime.parse("2026-12-24T09:30:00+05:30"), new BigDecimal("1250.5000"), 0.1f, 9876543210.0,
                "6F9619FF-8B86-D011-B42D-00C04FC964FF", "x", "x", "Zoë, \"1\"\nb");
        List<Object> empty = new ArrayList<>(Arrays.asList(new Object[12]));
        empty.set(0, 2);
        server.tables.add(new FakeTable("dbo", "T", columns, List.of(new Index(true, List.of("id"))),
                List.of(values, empty)));
        Run run = run("dbo.T");
        assertEquals(0, run.code(), run.output());
        assertEquals(List.of(List.of("1", "true", "2026-12-24", "2026-12-24T09:30:00", "2026-12-24T09:30:00+05:30",
                "1250.5", "0.1", "9876543210", "6F9619FF-8B86-D011-B42D-00C04FC964FF", "Zoë, \"1\"\nb"),
                List.of("2", "", "", "", "", "", "", "", "", "")), ZipFiles.rows(out, "dbo.T"));
        assertTrue(run.output().contains("photo") && run.output().contains("place"), run.output());
        assertFalse(dataStatements().getFirst().contains("[photo]"));
        assertTrue(ZipFiles.manifest(out).contains("{\"name\": \"on\", \"type\": \"bit\"}"));
    }

    @Test
    void anAbsentTableStopsBeforeTheExport() {
        people(5);
        Run run = run("dbo.People", "dbo.No");
        assertEquals(1, run.code());
        assertTrue(run.output().contains("dbo.No"), run.output());
        assertEquals(List.of(), dataStatements());
    }

    @Test
    void connectionErrorsAreClearAndKeepThePasswordSecret() {
        server.connectFailure = new SQLException("Login failed, " + Run.PASSWORD, "S0001", 18456);
        Run login = run("dbo.People");
        assertEquals(1, login.code());
        assertTrue(login.output().contains("refused the user name or the password"), login.output());
        assertFalse(login.output().contains(Run.PASSWORD));

        server.connectFailure = new SQLException("x", "08S01", 0, new CertificateException("y"));
        assertTrue(run("dbo.People").output().contains("certificate"));
    }

    @Test
    void theRealDriverTakesTheProperties() throws Exception {
        int port;
        try (ServerSocket socket = new ServerSocket(0)) {
            port = socket.getLocalPort();
        }
        Run run = Run.of(new SQLServerDriver(), 10, "sqlserver", "--host", "127.0.0.1", "--port", "" + port,
                "--database", "d", "--user", "u", "--out", out.toString(), "--table", "dbo.T");
        assertEquals(1, run.code());
        assertTrue(run.output().contains("cannot connect"), run.output());
        assertFalse(run.output().contains(Run.PASSWORD));
    }

    @Test
    void thePasswordNeverComesFromAnArgument() {
        for (String argument : List.of("--password=" + Run.PASSWORD, "--password", Run.PASSWORD)) {
            Run run = Run.of(server, 10, "sqlserver", "--host", "h", argument, Run.PASSWORD);
            assertEquals(2, run.code());
            assertFalse(run.output().contains(Run.PASSWORD), run.output());
        }
        Run none = Run.with(Map.of(), server, 10, "sqlserver", "--host", "h", "--database", "d", "--user", "u",
                "--out", out.toString(), "--table", "dbo.T");
        assertEquals(1, none.code());
        assertTrue(none.output().contains("PL_SOURCE_PASSWORD"), none.output());
    }
}
