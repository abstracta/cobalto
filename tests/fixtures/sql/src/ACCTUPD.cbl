       IDENTIFICATION DIVISION.
       PROGRAM-ID. ACCTUPD.
      * Synthetic program for Cobalto's own tests. It debits an account
      * with embedded SQL: it commits when the update works, and when it
      * fails it rolls back and returns 12. It needs a precompiler to be
      * compiled; Cobalto tests it without one ("exec_sql": "mock").
       DATA DIVISION.
       WORKING-STORAGE SECTION.
           EXEC SQL INCLUDE SQLCA END-EXEC.
           EXEC SQL
               INCLUDE DCLACCT
           END-EXEC.
           EXEC SQL BEGIN DECLARE SECTION END-EXEC.
       01  WS-NEW-BALANCE            PIC S9(9)V99 PACKED-DECIMAL.
           EXEC SQL END DECLARE SECTION END-EXEC.
       LINKAGE SECTION.
       01  LK-ACCOUNT-ID             PIC X(10).
       01  LK-AMOUNT                 PIC S9(9)V99 PACKED-DECIMAL.
       01  LK-RC                     PIC 9(2).
       PROCEDURE DIVISION USING LK-ACCOUNT-ID LK-AMOUNT LK-RC.
       0000-MAIN.
           MOVE 0 TO LK-RC
           PERFORM 1000-READ-ACCOUNT
           IF LK-RC = 0
               PERFORM 2000-DEBIT
           END-IF
           GOBACK.
       1000-READ-ACCOUNT.
           MOVE LK-ACCOUNT-ID TO ACC-ID
           EXEC SQL
               SELECT ACC_BAL
                 INTO :ACC-BAL
                 FROM ACCOUNT
                WHERE ACC_ID = :ACC-ID
           END-EXEC
           EVALUATE SQLCODE
               WHEN 0
                   CONTINUE
               WHEN 100
                   MOVE 4 TO LK-RC
               WHEN OTHER
                   MOVE 16 TO LK-RC
           END-EVALUATE.
       2000-DEBIT.
           IF LK-AMOUNT > ACC-BAL
               MOVE 8 TO LK-RC
           ELSE
               COMPUTE WS-NEW-BALANCE = ACC-BAL - LK-AMOUNT
               EXEC SQL
                   UPDATE ACCOUNT
                      SET ACC_BAL = :WS-NEW-BALANCE
                    WHERE ACC_ID = :ACC-ID
               END-EXEC
               IF SQLCODE = 0
                   EXEC SQL COMMIT END-EXEC
               ELSE
                   EXEC SQL ROLLBACK END-EXEC
                   MOVE 12 TO LK-RC
               END-IF
           END-IF.
