       IDENTIFICATION DIVISION.
       PROGRAM-ID. ACCTLIST.
      * Synthetic program for Cobalto's own tests. It counts the
      * accounts of a cursor; an SQL error goes to the error routine
      * through EXEC SQL WHENEVER. It needs a precompiler to be
      * compiled; Cobalto tests it without one ("exec_sql": "mock").
       DATA DIVISION.
       WORKING-STORAGE SECTION.
           EXEC SQL INCLUDE SQLCA END-EXEC.
       01  WS-ID                     PIC X(10).
       01  WS-COUNT                  PIC 9(4) VALUE 0.
       01  WS-RC                     PIC 9(2) VALUE 0.
           EXEC SQL DECLARE C1 CURSOR FOR
               SELECT ACC_ID FROM ACCOUNT
           END-EXEC.
       PROCEDURE DIVISION.
       0000-MAIN.
           EXEC SQL WHENEVER SQLERROR GO TO 9000-SQL-ERROR END-EXEC
           MOVE 0 TO WS-COUNT WS-RC
           EXEC SQL OPEN C1 END-EXEC
           PERFORM UNTIL SQLCODE = 100
               EXEC SQL FETCH C1 INTO :WS-ID END-EXEC
               IF SQLCODE = 0
                   ADD 1 TO WS-COUNT
               END-IF
           END-PERFORM
           EXEC SQL CLOSE C1 END-EXEC
           GOBACK.
       9000-SQL-ERROR.
           EXEC SQL WHENEVER SQLERROR CONTINUE END-EXEC
           MOVE 16 TO WS-RC
           EXEC SQL ROLLBACK END-EXEC
           GOBACK.
