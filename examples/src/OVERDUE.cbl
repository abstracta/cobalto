       >>SOURCE FORMAT IS FREE
*> Synthetic program in free format: late-payment reminders. It reads
*> the receivables file, charges a late fee on each invoice more than
*> 30 days overdue, calls NOTIFY to send the reminder and writes one
*> line per reminder to a report. NOTIFY stands for a service outside
*> this project, so the suite mocks it. All the data is made up.
IDENTIFICATION DIVISION.
PROGRAM-ID. OVERDUE.
ENVIRONMENT DIVISION.
INPUT-OUTPUT SECTION.
FILE-CONTROL.
    SELECT RECV-FILE ASSIGN TO "build/receivables.dat"
        ORGANIZATION IS SEQUENTIAL
        FILE STATUS IS WS-RECV-STATUS.
    SELECT REMIND-FILE ASSIGN TO "build/reminders.dat"
        ORGANIZATION IS SEQUENTIAL
        FILE STATUS IS WS-REMIND-STATUS.
DATA DIVISION.
FILE SECTION.
FD  RECV-FILE.
01  RECV-REC.
    05  RECV-INVOICE          PIC X(8).
    05  RECV-CUSTOMER         PIC X(10).
    05  RECV-AMOUNT           PIC 9(7)V99.
    05  RECV-DAYS-LATE        PIC 9(3).
FD  REMIND-FILE.
01  REMIND-REC                PIC X(60).
WORKING-STORAGE SECTION.
01  WS-RECV-STATUS            PIC XX.
01  WS-REMIND-STATUS          PIC XX.
01  WS-EOF                    PIC X VALUE "N".
    88  WS-END-OF-FILE        VALUE "Y".
01  WS-GRACE-DAYS             PIC 9(3) VALUE 30.
01  WS-FEE-RATE               PIC V999 VALUE .015.
01  WS-MIN-FEE                PIC 9(3)V99 VALUE 10.00.
01  WS-FEE                    PIC 9(7)V99.
01  WS-READ-COUNT             PIC 9(5).
01  WS-REMIND-COUNT           PIC 9(5).
01  WS-TOTAL-FEES             PIC 9(9)V99.
*> what goes to NOTIFY, and the result it gives back
01  WS-NOTICE.
    05  WS-N-INVOICE          PIC X(8).
    05  WS-N-CUSTOMER         PIC X(10).
    05  WS-N-FEE              PIC 9(7)V99.
    05  WS-N-RESULT           PIC XX.
        88  WS-N-SENT         VALUE "00".
01  WS-REMIND-LINE.
    05  WS-R-INVOICE          PIC X(8).
    05  FILLER                PIC X VALUE SPACE.
    05  WS-R-CUSTOMER         PIC X(10).
    05  FILLER                PIC X VALUE SPACE.
    05  WS-R-FEE              PIC Z(6)9.99.
    05  FILLER                PIC X VALUE SPACE.
    05  WS-R-TEXT             PIC X(29).
PROCEDURE DIVISION.
0000-MAIN.
    PERFORM 1000-OPEN
    PERFORM 2000-PROCESS UNTIL WS-END-OF-FILE
    PERFORM 3000-CLOSE
    STOP RUN.
1000-OPEN.
    OPEN INPUT RECV-FILE
    OPEN OUTPUT REMIND-FILE.
2000-PROCESS.
    READ RECV-FILE
        AT END SET WS-END-OF-FILE TO TRUE
        NOT AT END
            ADD 1 TO WS-READ-COUNT
            IF RECV-DAYS-LATE > WS-GRACE-DAYS
                PERFORM 2100-FEE
                PERFORM 2200-REMIND
            END-IF
    END-READ.
2100-FEE. *> 1.5% of the amount, never less than the minimum fee
    COMPUTE WS-FEE ROUNDED = RECV-AMOUNT * WS-FEE-RATE
    IF WS-FEE < WS-MIN-FEE
        MOVE WS-MIN-FEE TO WS-FEE
    END-IF
    ADD WS-FEE TO WS-TOTAL-FEES.
2200-REMIND.
    MOVE RECV-INVOICE TO WS-N-INVOICE
    MOVE RECV-CUSTOMER TO WS-N-CUSTOMER
    MOVE WS-FEE TO WS-N-FEE
    MOVE SPACES TO WS-N-RESULT
    CALL "NOTIFY" USING WS-NOTICE
    MOVE RECV-INVOICE TO WS-R-INVOICE
    MOVE RECV-CUSTOMER TO WS-R-CUSTOMER
    MOVE WS-FEE TO WS-R-FEE
    IF WS-N-SENT
        MOVE "REMINDER SENT" TO WS-R-TEXT
    ELSE
        MOVE "REMINDER NOT SENT" TO WS-R-TEXT
    END-IF
    WRITE REMIND-REC FROM WS-REMIND-LINE
    ADD 1 TO WS-REMIND-COUNT.
3000-CLOSE.
    CLOSE RECV-FILE REMIND-FILE.
