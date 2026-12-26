package app.prooflead.connector;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.file.Path;
import java.util.List;
import org.junit.jupiter.api.Test;

class ArgumentsTest {
    @Test
    void tablesCanFollowOneOptionOrMore() throws Exception {
        Arguments arguments = Arguments.parse("sqlserver", "--table", "dbo.A", "dbo.B", "--host", "h", "--database",
                "d", "--user", "u", "--out", "o.zip", "--table", "x.C.D");
        assertEquals(List.of("dbo.A", "dbo.B", "x.C.D"), arguments.tables());
        assertEquals("h", arguments.host());
        assertEquals(Path.of("o.zip"), arguments.out());
    }

    @Test
    void incorrectArgumentsAreRefused() {
        for (String line : List.of("", "other", "access", "access --out a.zip", "access a.mdb", "access a.mdb b.mdb --out a.zip",
                "access a.mdb --out", "access a.mdb --out a.zip --table", "access a.mdb --out a.zip --host h",
                "sqlserver --host h --database d --user u --out a.zip",
                "sqlserver --host h --database d --user u --out a.zip --table NoSchema",
                "sqlserver --host h --database d --user u --out a.zip --table .x",
                "sqlserver --database d --user u --out a.zip --table a.b",
                "sqlserver --host h --host i --database d --user u --out a.zip --table a.b",
                "sqlserver --host h --port 70000 --database d --user u --out a.zip --table a.b",
                "sqlserver --host h --port x --database d --user u --out a.zip --table a.b")) {
            assertThrows(UsageException.class, () -> Arguments.parse(line.isEmpty() ? new String[0] : line.split(" ")),
                    line);
        }
    }

    @Test
    void helpShowsTheTwoCommands() {
        Run run = Run.of(null, 10, "--help");
        assertEquals(0, run.code());
        assertTrue(run.output().contains("access FILE") && run.output().contains("sqlserver --host"));
        assertEquals(2, Run.of(null, 10).code());
    }
}
