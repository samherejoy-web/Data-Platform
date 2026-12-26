package app.prooflead.connector;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.time.LocalTime;
import java.time.OffsetDateTime;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeFormatterBuilder;
import java.util.Locale;

/** The text form of each value. It is the same form as in {@code imports/readers.py} on the server. */
final class Values {
    private static final DateTimeFormatter DATE_TIME = new DateTimeFormatterBuilder()
            .append(DateTimeFormatter.ISO_LOCAL_DATE).appendLiteral(' ').append(DateTimeFormatter.ISO_LOCAL_TIME)
            .toFormatter(Locale.ROOT);

    private Values() {}

    /** No exponent, and no zeros after the last digit. So a phone number in a number column stays complete. */
    static String number(BigDecimal value) {
        return value.signum() == 0 ? "0" : value.stripTrailingZeros().toPlainString();
    }

    static String number(double value) {
        return Double.isFinite(value) ? number(BigDecimal.valueOf(value)) : "";
    }

    /** Float.toString gives the short form. A change to double adds digits that the source does not have. */
    static String number(float value) {
        return Float.isFinite(value) ? number(new BigDecimal(Float.toString(value))) : "";
    }

    static String dateTime(LocalDateTime value) {
        return value.toLocalTime().equals(LocalTime.MIDNIGHT)
                ? value.toLocalDate().toString()
                : DATE_TIME.format(value);
    }

    static String dateTime(OffsetDateTime value) {
        return DATE_TIME.format(value) + DateTimeFormatter.ofPattern("xxx", Locale.ROOT).format(value);
    }
}
