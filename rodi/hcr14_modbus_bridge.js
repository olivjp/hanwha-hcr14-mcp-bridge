// ============================================================================
// Hanwha HCR-14 — Script Ponte Modbus TCP (Rodi S/W v3.003.000.002 / ES5)
// ============================================================================
// Colar dentro de um bloco `{/}` (script) dentro de um `loop` ("Always apply")
// no programa `Teste_IA` do Teach Pendant, SEGUIDO de um bloco visual `wait`
// de 0.05 s (obrigatório para evitar o erro [CODE 45201]).
//
// Sinais necessários em Device Setting -> MODBUS TCP (IP do notebook, Slave ID 1):
//   MB_CMD    : Register Input  | Address 128 | Quantity 16 | 10 Hz
//   MB_ACK    : Register Output | Address 144 | Quantity  1 | 10 Hz
//   MB_STATUS : Register Output | Address 145 | Quantity  1 | 10 Hz
// Opcional (protocolo v2, MOVE_L_BATCH cmd=6 — só se modbus_batch_max_poses >= 2 no bridge):
//   MB_BATCH  : Register Input  | Address 150 | Quantity 97 | mesma frequência do MB_CMD
//   MB_BATCH[0] = tag (== seq); MB_BATCH[1+6i .. 6+6i] = pose i (x, y, z, rx, ry, rz) * 10
//   Sem o sinal MB_BATCH o script continua funcionando para cmd 1..4/99 (MB_BATCH só é
//   avaliado quando cmd == 6).
// IMPORTANTE: Após criar/alterar sinais MODBUS I/O, REINICIAR o controlador/Rodi
// (evita [CODE 45100] ReferenceError).
// ============================================================================

var seq = Convert.uInt16ToInt16(MB_CMD[0]);
var ack = Convert.uInt16ToInt16(MB_ACK);

var cmd = Convert.uInt16ToInt16(MB_CMD[1]);
// MB_BATCH chega num sinal separado (outra leitura FC 0x04): só executa o lote quando a tag
// confirma que MB_CMD e MB_BATCH vieram do mesmo comando; senão tenta de novo no próximo loop.
var payloadReady = (cmd != 6) || (Convert.uInt16ToInt16(MB_BATCH[0]) == seq);

// ack == -seq significa que este seq já foi concluído com ERR: não reexecutar.
if (seq > 0 && seq != ack && seq != -ack && payloadReady) {
    MB_STATUS = 1; // BUSY

    var p1 = Convert.uInt16ToInt16(MB_CMD[2]) / 10.0;
    var p2 = Convert.uInt16ToInt16(MB_CMD[3]) / 10.0;
    var p3 = Convert.uInt16ToInt16(MB_CMD[4]) / 10.0;
    var p4 = Convert.uInt16ToInt16(MB_CMD[5]) / 10.0;
    var p5 = Convert.uInt16ToInt16(MB_CMD[6]) / 10.0;
    var p6 = Convert.uInt16ToInt16(MB_CMD[7]) / 10.0;
    var vel = Convert.uInt16ToInt16(MB_CMD[8]);
    var acc = Convert.uInt16ToInt16(MB_CMD[9]);

    if (cmd == 1) {
        // MOVE_L
        var blend = Convert.uInt16ToInt16(MB_CMD[10]) / 10.0;
        var opts = blend > 0 ? {"precisely": false, "radius": blend} : {"precisely": true};
        moveLinear('tcp', {"x": p1, "y": p2, "z": p3, "rx": p4, "ry": p5, "rz": p6}, vel, acc, opts);
        MB_STATUS = 0;
    } else if (cmd == 2) {
        // MOVE_ARC
        var v1 = Convert.uInt16ToInt16(MB_CMD[10]) / 10.0;
        var v2 = Convert.uInt16ToInt16(MB_CMD[11]) / 10.0;
        var v3 = Convert.uInt16ToInt16(MB_CMD[12]) / 10.0;
        var v4 = Convert.uInt16ToInt16(MB_CMD[13]) / 10.0;
        var v5 = Convert.uInt16ToInt16(MB_CMD[14]) / 10.0;
        var v6 = Convert.uInt16ToInt16(MB_CMD[15]) / 10.0;
        moveArc(
            'tcp',
            {"x": v1, "y": v2, "z": v3, "rx": v4, "ry": v5, "rz": v6},
            {"x": p1, "y": p2, "z": p3, "rx": p4, "ry": p5, "rz": p6},
            vel, acc, 0, 0, {"precisely": true}
        );
        MB_STATUS = 0;
    } else if (cmd == 3) {
        // MOVE_J
        moveJoint([p1, p2, p3, p4, p5, p6], vel, acc, {"precisely": true});
        MB_STATUS = 0;
    } else if (cmd == 4) {
        // SET_DO (Pistola Makita DCG180)
        var pin = Convert.uInt16ToInt16(MB_CMD[2]);
        var st = Convert.uInt16ToInt16(MB_CMD[3]);
        setGeneralDigitalOutput(pin, st == 1);
        MB_STATUS = 0;
    } else if (cmd == 6) {
        // MOVE_L_BATCH: n poses com blend nas intermediárias e parada precisa na última
        var n = Convert.uInt16ToInt16(MB_CMD[2]);
        var bblend = Convert.uInt16ToInt16(MB_CMD[10]) / 10.0;
        if (n < 1 || n > 16) {
            MB_STATUS = 2; // ERR: tamanho de lote inválido
        } else {
            for (var i = 0; i < n; i++) {
                var o = 1 + 6 * i;
                var bopts = (i < n - 1 && bblend > 0) ? {"precisely": false, "radius": bblend} : {"precisely": true};
                moveLinear('tcp', {
                    "x": Convert.uInt16ToInt16(MB_BATCH[o]) / 10.0,
                    "y": Convert.uInt16ToInt16(MB_BATCH[o + 1]) / 10.0,
                    "z": Convert.uInt16ToInt16(MB_BATCH[o + 2]) / 10.0,
                    "rx": Convert.uInt16ToInt16(MB_BATCH[o + 3]) / 10.0,
                    "ry": Convert.uInt16ToInt16(MB_BATCH[o + 4]) / 10.0,
                    "rz": Convert.uInt16ToInt16(MB_BATCH[o + 5]) / 10.0
                }, vel, acc, bopts);
            }
            MB_STATUS = 0;
        }
    } else if (cmd == 99) {
        // STOP seguro
        setGeneralDigitalOutput(0, false);
        MB_STATUS = 0;
    } else {
        MB_STATUS = 2; // ERR: comando não suportado
    }

    // ERR vai no próprio ACK (-seq): MB_ACK e MB_STATUS são escritos pelo Rodi em transações
    // separadas e sem ordem garantida, então o bridge não pode depender do MB_STATUS.
    // -seq em complemento de dois (65536 - seq): o sinal é uint16, como na leitura com uInt16ToInt16.
    MB_ACK = (MB_STATUS == 2) ? (65536 - seq) : seq;
}
