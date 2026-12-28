package app.prooflead.connector;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.math.BigDecimal;
import java.time.OffsetDateTime;
import org.junit.jupiter.api.Test;

class ValuesTest {
    @Test
    void aNumberHasNoExponentAndNoExtraDigits() {
        assertEquals("0", Values.number(new BigDecimal("0.0000")));
        assertEquals("1000", Values.number(new BigDecimal("1E+3")));
        assertEquals("919876543210", Values.number(919876543210.0));
        assertEquals("0.1", Values.number(0.1f));
        assertEquals("", Values.number(Double.NaN));
    }

    @Test
    void anOffsetIsAlwaysANumber() {
        assertEquals("2026-12-24 09:30:00+00:00", Values.dateTime(OffsetDateTime.parse("2026-12-24T09:30:00Z")));
    }
}
