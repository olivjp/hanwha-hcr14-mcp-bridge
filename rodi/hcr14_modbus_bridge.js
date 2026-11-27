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
// IMPORTANTE: Após criar/alterar sinais MODBUS I/O, REINICIAR o controlador/Rodi
// (evita [CODE 45100] ReferenceError).
// ============================================================================

var seq = Convert.uInt16ToInt16(MB_CMD[0]);
var ack = Convert.uInt16ToInt16(MB_ACK);

if (seq > 0 && seq != ack) {
    var cmd = Convert.uInt16ToInt16(MB_CMD[1]);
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
    } else if (cmd == 99) {
        // STOP seguro
        setGeneralDigitalOutput(0, false);
        MB_STATUS = 0;
    } else {
        MB_STATUS = 2; // ERR: comando não suportado
    }

    MB_ACK = seq;
}
