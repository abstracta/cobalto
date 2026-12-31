      *> Synthetic batch step: deletes the cancelled items of every
      *> order, then takes a checkpoint.
       IDENTIFICATION DIVISION.
       PROGRAM-ID. ORDPURGE.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01  ORDER-ROOT.
           05  ORDER-ID              PIC 9(6).
       01  ORDER-ITEM.
           05  ITEM-NO               PIC 9(3).
           05  ITEM-STATE            PIC X.
               88  ITEM-CANCELLED    VALUE "C".
       01  WS-DELETED                PIC 9(4).
       01  WS-CHKP-ID                PIC X(8) VALUE "PURGE001".
       01  WS-END                    PIC X.
           88  END-OF-ORDERS         VALUE "Y".
       LINKAGE SECTION.
       01  IO-PCB                    PIC X(36).
       01  ORDER-PCB                 PIC X(50).
       PROCEDURE DIVISION USING IO-PCB ORDER-PCB.
       0000-MAIN.
           MOVE ZERO TO WS-DELETED
           MOVE "N" TO WS-END
           PERFORM 1000-NEXT-ORDER UNTIL END-OF-ORDERS
           EXEC DLI CHKP ID(WS-CHKP-ID) END-EXEC
           GOBACK.
       1000-NEXT-ORDER.
           EXEC DLI GN USING PCB(2)
               SEGMENT(ORDROOT) INTO(ORDER-ROOT) SEGLENGTH(6)
           END-EXEC
           IF DIBSTAT = "GB"
               SET END-OF-ORDERS TO TRUE
           ELSE
               PERFORM 2000-NEXT-ITEM
               PERFORM 2000-NEXT-ITEM UNTIL DIBSTAT = "GE"
           END-IF.
       2000-NEXT-ITEM.
           EXEC DLI GNP USING PCB(2)
               SEGMENT(ORDITEM) INTO(ORDER-ITEM) SEGLENGTH(4)
           END-EXEC
           IF DIBSTAT = SPACES AND ITEM-CANCELLED
               EXEC DLI DLET USING PCB(2)
                   SEGMENT(ORDITEM) FROM(ORDER-ITEM) SEGLENGTH(4)
               END-EXEC
               ADD 1 TO WS-DELETED
           END-IF.
