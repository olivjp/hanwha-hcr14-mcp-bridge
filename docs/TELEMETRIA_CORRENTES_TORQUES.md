# Telemetria no Hanwha HCR-14: Ângulos, Temperaturas, Correntes e Torques

## 1. Registradores Nativos Validados (`192.168.1.104:502`, FC `0x03`)

| Endereço (0-based) | Qtd | Tipo / Escala | Conteúdo | Status |
| :--- | :---: | :--- | :--- | :--- |
| `128..255` | 128 | `int16` | Holding Registers livres (FC `0x03` / `0x04` espelhados) | Validado ao vivo |
| `300..305` | 6 | `int16`, `0.1°` | **Ângulos atuais das juntas `J1..J6`** | Validado ao vivo |
| `330..335` | 6 | `int16`, `°C` | **Temperaturas atuais das juntas `J1..J6`** | Validado ao vivo |
| `400..405` | 6 | `int16`, `0.1 mm` / `0.1°` | **Pose cartesiana do TCP (`X, Y, Z, Rx, Ry, Rz`)** | Validado ao vivo |

---

## 2. Como Descobrir o Mapeamento de Correntes, Torques e Velocidades

No editor ES5 do Rodi `v3.003.000.002`, a aba `Functions → current` expõe apenas `getCurrentPose`, `getCurrentJoint` e `getCurrentJointSpeed` (não há função ES5 nativa para corrente ou torque). Entretanto, o servidor Modbus interno organiza blocos em passos de 10 (`300..305`, `330..335`, `400..405`), deixando blocos candidatos de 6 registradores altamente prováveis:

| Bloco candidato | Hipótese | Assinatura para confirmar na tela `Monitoring` do Teach Pendant |
| :--- | :--- | :--- |
| `256..269` | Flags de estado / segurança | Muda entre parado, freio liberado e em execução |
| `270..275` | Posição de juntas (padrão UR) | Comparar com `300..305` |
| `280..285` | Velocidade de juntas (padrão UR) | Zero parado; varia só durante movimento |
| `290..295` | Correntes `J1..J6` (padrão UR, `mA`) | **Não-zero parado** (`J2`/`J3` sustentam gravidade) |
| `310..315` | **Velocidades das juntas `J1..J6`** | Zero parado; varia proporcional à velocidade em `MOVE_J` |
| `320..325` | **Correntes dos motores `J1..J6`** (ou torques) | **Não-zero parado** com servos ligados; varia ao aplicar leve pressão manual |
| `340..345` | **Torques de junta** (`N·m` × 10 ou × 100) | Comparar com `Torque [Nm]` na aba `Monitoring` |
| `350..355` / `360..365` | Torques externos estimados / modos | Muda imediatamente sob leve esforço manual na ponta |
| `410..415` / `420..425` | Velocidade TCP / Força-Torque TCP (`Fx..Mz`) | Varia ao empurrar levemente a flange em `X/Y/Z` |

---

## 3. Protocolo Experimental Seguro (Somente Leitura)

### Passo 1 — Varredura Estática (Robô Parado, Servos Energizados)
```bash
python scan_telemetry.py --host 192.168.1.104 --fc 3
python scan_telemetry.py --host 192.168.1.104 --fc 4
```
Compare todos os blocos marcados como **`ATIVO`** com os valores instantâneos de `Current [A]` e `Torque [Nm]` exibidos na tela **`Monitoring`** do Teach Pendant para identificar tanto o endereço inicial quanto o fator de escala (ex.: `1.85 A` lido como `185` = `0.01 A`, ou `1850` = `1 mA`).

### Passo 2 — Varredura Diferencial (`--diff 5`)
```bash
python scan_telemetry.py --host 192.168.1.104 --diff 5
```
Execute dois testes independentes durante os 5 segundos:
1. **Esforço estático (isola Corrente/Torque de Velocidade):** com o braço **parado**, faça uma leve pressão constante com a mão na ponta (sem disparar parada de colisão). Registradores de velocidade permanecem em `0`; registradores de corrente e torque variam claramente.
2. **Movimento lento em `J6` (isola Velocidade):** gire apenas `J6` com `Speed = 10%`; o registrador de velocidade de `J6` (offset `+5`) muda isoladamente.

### Passo 3 — Varredura Ampla (`0..600`) se Necessário
```bash
python -c "from modbus_transport import ModbusTCPClient; c=ModbusTCPClient('192.168.1.104',502); [print(f'{a:3d}..{a+19:3d}:', c.read_int16_registers(a,20)) for a in range(0,600,20)]"
```

### Passo 4 — Alternativas se `Rodi v3.003` Não Expuser Corrente/Torque em Modbus
- Consultar o apêndice **Modbus TCP Server Address Map** no manual oficial da Hanwha Robotics (ou no IPC Windows da controladora acessível via RDP `3389/TCP`) para verificar registradores extras ou tipo `float32` (2 registradores por canal).
- Para controle preciso de força/contato na ferramenta, utilizar um **sensor F/T 6 eixos externo na flange**, pois a estimação apenas por corrente de motor (`τ_i ≈ K_t,i · N_i · I_i`) sofre atrito interno das reduções harmônicas.
