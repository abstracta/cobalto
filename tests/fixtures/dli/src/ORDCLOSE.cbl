      *> Synthetic restartable batch step: closes the orders from
      *> WS-NEXT on, one checkpoint for each. The last order and the
      *> customer of an order are read from two databases, PCB 2 and 3.
       IDENTIFICATION DIVISION.
       PROGRAM-ID. ORDCLOSE.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  ORDER-ROOT.
           05  ORDER-ID              PIC 9(6).
           05  ORDER-CUSTOMER        PIC 9(4).
           05  ORDER-STATE           PIC X.
       01  CUSTOMER-ROOT.
           05  CUSTOMER-ID           PIC 9(4).
           05  CUSTOMER-BLOCKED      PIC X.
       01  WS-RESTART.
           05  WS-NEXT               PIC 9(6).
           05  WS-CLOSED             PIC 9(4).
       01  WS-LAST                   PIC 9(6).
       01  WS-CHKP-ID                PIC X(8).
       LINKAGE SECTION.
       01  IO-PCB                    PIC X(36).
       01  ORDER-PCB                 PIC X(50).
       01  CUSTOMER-PCB              PIC X(50).
       PROCEDURE DIVISION USING IO-PCB ORDER-PCB CUSTOMER-PCB.
       0000-MAIN.
           MOVE 1 TO WS-NEXT
           MOVE ZERO TO WS-CLOSED
           EXEC DLI XRST MAXLENGTH(100)
               AREA1(WS-RESTART) LENGTH1(10)
           END-EXEC
           EXEC DLI GU USING PCB(2)
               SEGMENT(ORDROOT) INTO(ORDER-ROOT) LAST
           END-EXEC
           MOVE ORDER-ID TO WS-LAST
           PERFORM 1000-CLOSE-ORDER UNTIL WS-NEXT > WS-LAST
           GOBACK.
       1000-CLOSE-ORDER.
           EXEC DLI GHU USING PCB(2)
               SEGMENT(ORDROOT) INTO(ORDER-ROOT)
               WHERE(ORDKEY = WS-NEXT)
           END-EXEC
           IF DIBSTAT = SPACES
               PERFORM 2000-CLOSE-IF-ALLOWED
           END-IF
           ADD 1 TO WS-NEXT
           MOVE WS-NEXT TO WS-CHKP-ID
           EXEC DLI SYMCHKP ID(WS-CHKP-ID)
               AREA1(WS-RESTART) LENGTH1(10)
           END-EXEC.
       2000-CLOSE-IF-ALLOWED.
           EXEC DLI GU USING PCB(3)
               SEGMENT(CUSTROOT) INTO(CUSTOMER-ROOT)
               WHERE(CUSTKEY = ORDER-CUSTOMER)
           END-EXEC
           IF DIBSTAT = SPACES AND CUSTOMER-BLOCKED NOT = "Y"
               MOVE "C" TO ORDER-STATE
               EXEC DLI REPL USING PCB(2)
                   SEGMENT(ORDROOT) FROM(ORDER-ROOT)
               END-EXEC
               ADD 1 TO WS-CLOSED
           END-IF.
