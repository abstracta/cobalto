      * Synthetic DCLGEN-style member for the ACCOUNT table.
           EXEC SQL DECLARE ACCOUNT TABLE
             ( ACC_ID                         CHAR(10) NOT NULL,
               ACC_BAL                        DECIMAL(11, 2) NOT NULL
             ) END-EXEC.
       01  DCLACCOUNT.
           05  ACC-ID                PIC X(10).
           05  ACC-BAL               PIC S9(9)V99 PACKED-DECIMAL.
