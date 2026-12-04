       IDENTIFICATION DIVISION.
       PROGRAM-ID. POSTTXN.
      * Sample batch step: posting of the day's transactions to the
      * account balances. It reads a flat file of fixed-length
      * transactions, updates the balance of each account with
      * embedded SQL, writes the transactions it cannot post to a
      * rejects file, and ends with a return code that the job reads
      * to decide whether the next step runs:
      *    0  every transaction posted and committed
      *    4  committed, with rejects
      *   12  deadlock (SQLCODE -911): rolled back, nothing committed
      *   16  any other SQL error: rolled back, nothing committed
      * The control record is written only after the COMMIT. All the
      * data is made up.
      *
      * An SQL error stops the read loop through WS-ABORT, and the
      * main paragraph rolls back and stops. A STOP RUN inside a
      * paragraph reached with PERFORM, the usual abend paragraph,
      * would not stop its caller in Cobalto's in-program copy
      * (issue #53), and the copy would go on to the COMMIT.
      *
      * It needs a precompiler to be compiled. With the GnuCOBOL
      * profiles, Cobalto tests it with no precompiler and no database
      * ("exec_sql": "mock"), from its in-program suite.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT TXN-FILE ASSIGN TO "build/txns.dat"
               ORGANIZATION IS SEQUENTIAL
               FILE STATUS IS WS-TXN-STATUS.
           SELECT REJECT-FILE ASSIGN TO "build/txnrej.dat"
               ORGANIZATION IS SEQUENTIAL
               FILE STATUS IS WS-REJECT-STATUS.
           SELECT CONTROL-FILE ASSIGN TO "build/txnctl.dat"
               ORGANIZATION IS SEQUENTIAL
               FILE STATUS IS WS-CONTROL-STATUS.
       DATA DIVISION.
       FILE SECTION.
       FD  TXN-FILE.
       01  TXN-REC.
           05  TXN-ID                PIC X(8).
           05  TXN-ACCOUNT           PIC X(10).
           05  TXN-TYPE              PIC X.
               88  TXN-CREDIT        VALUE "C".
               88  TXN-DEBIT         VALUE "D".
           05  TXN-AMOUNT            PIC 9(9)V99.
           05  FILLER                PIC X(10).
       FD  REJECT-FILE.
       01  REJECT-REC                PIC X(40).
       FD  CONTROL-FILE.
       01  CONTROL-REC               PIC X(40).
       WORKING-STORAGE SECTION.
           EXEC SQL INCLUDE SQLCA END-EXEC.
           EXEC SQL BEGIN DECLARE SECTION END-EXEC.
       01  HV-ACCOUNT                PIC X(10).
       01  HV-DELTA                  PIC S9(9)V99 PACKED-DECIMAL.
           EXEC SQL END DECLARE SECTION END-EXEC.
       01  WS-TXN-STATUS             PIC XX.
       01  WS-REJECT-STATUS          PIC XX.
       01  WS-CONTROL-STATUS         PIC XX.
       01  WS-EOF                    PIC X VALUE "N".
           88  WS-END-OF-FILE        VALUE "Y".
       01  WS-ABORT                  PIC X VALUE "N".
           88  WS-ABORTED            VALUE "Y".
       01  WS-RC                     PIC 9(2) VALUE 0.
       01  WS-READ-COUNT             PIC 9(5).
       01  WS-POSTED-COUNT           PIC 9(5).
       01  WS-REJECT-COUNT           PIC 9(5).
       01  WS-NET-AMOUNT             PIC S9(11)V99.
       01  WS-REJECT-LINE.
           05  WS-R-ID               PIC X(8).
           05  FILLER                PIC X VALUE SPACE.
           05  WS-R-ACCOUNT          PIC X(10).
           05  FILLER                PIC X VALUE SPACE.
           05  WS-R-REASON           PIC X(20).
       01  WS-CONTROL-LINE.
           05  FILLER                PIC X(8) VALUE "CONTROL ".
           05  WS-C-READ             PIC 9(5).
           05  FILLER                PIC X VALUE SPACE.
           05  WS-C-POSTED           PIC 9(5).
           05  FILLER                PIC X VALUE SPACE.
           05  WS-C-REJECTED         PIC 9(5).
           05  FILLER                PIC X VALUE SPACE.
           05  WS-C-NET              PIC -(10)9.99.
       PROCEDURE DIVISION.
       0000-MAIN.
           PERFORM 1000-INIT
           PERFORM 2000-PROCESS
           IF WS-ABORTED
               EXEC SQL ROLLBACK END-EXEC
           ELSE
               EXEC SQL COMMIT END-EXEC
               PERFORM 3000-WRITE-CONTROL
               IF WS-REJECT-COUNT > 0
                   MOVE 4 TO WS-RC
               END-IF
           END-IF
           CLOSE TXN-FILE REJECT-FILE CONTROL-FILE
           MOVE WS-RC TO RETURN-CODE
           STOP RUN.
       1000-INIT.
           MOVE ZERO TO WS-READ-COUNT WS-POSTED-COUNT WS-REJECT-COUNT
                        WS-NET-AMOUNT WS-RC
           MOVE "N" TO WS-EOF WS-ABORT
           OPEN INPUT TXN-FILE
                OUTPUT REJECT-FILE CONTROL-FILE.
       2000-PROCESS.
           PERFORM 2100-READ-TXN
           PERFORM UNTIL WS-END-OF-FILE OR WS-ABORTED
               PERFORM 2200-POST-TXN
               IF NOT WS-ABORTED
                   PERFORM 2100-READ-TXN
               END-IF
           END-PERFORM.
       2100-READ-TXN.
           READ TXN-FILE
               AT END
                   SET WS-END-OF-FILE TO TRUE
               NOT AT END
                   ADD 1 TO WS-READ-COUNT
           END-READ.
       2200-POST-TXN.
           IF TXN-CREDIT OR TXN-DEBIT
               PERFORM 2300-UPDATE-BALANCE
           ELSE
               MOVE "INVALID TYPE" TO WS-R-REASON
               PERFORM 2400-WRITE-REJECT
           END-IF.
       2300-UPDATE-BALANCE.
           MOVE TXN-ACCOUNT TO HV-ACCOUNT
           IF TXN-CREDIT
               MOVE TXN-AMOUNT TO HV-DELTA
           ELSE
               COMPUTE HV-DELTA = 0 - TXN-AMOUNT
           END-IF
           EXEC SQL
               UPDATE ACCOUNT
                  SET ACC_BAL = ACC_BAL + :HV-DELTA
                WHERE ACC_ID = :HV-ACCOUNT
           END-EXEC
           EVALUATE SQLCODE
               WHEN 0
                   ADD 1 TO WS-POSTED-COUNT
                   ADD HV-DELTA TO WS-NET-AMOUNT
               WHEN 100
                   MOVE "ACCOUNT NOT FOUND" TO WS-R-REASON
                   PERFORM 2400-WRITE-REJECT
               WHEN -911
                   MOVE 12 TO WS-RC
                   SET WS-ABORTED TO TRUE
               WHEN OTHER
                   MOVE 16 TO WS-RC
                   SET WS-ABORTED TO TRUE
           END-EVALUATE.
       2400-WRITE-REJECT.
           MOVE TXN-ID TO WS-R-ID
           MOVE TXN-ACCOUNT TO WS-R-ACCOUNT
           WRITE REJECT-REC FROM WS-REJECT-LINE
           ADD 1 TO WS-REJECT-COUNT.
       3000-WRITE-CONTROL.
           MOVE WS-READ-COUNT TO WS-C-READ
           MOVE WS-POSTED-COUNT TO WS-C-POSTED
           MOVE WS-REJECT-COUNT TO WS-C-REJECTED
           MOVE WS-NET-AMOUNT TO WS-C-NET
           WRITE CONTROL-REC FROM WS-CONTROL-LINE.
       END PROGRAM POSTTXN.
