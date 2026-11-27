# Guia de Configuração no Teach Pendant — Hanwha HCR-14 (`Rodi v3.003.000.002`)

Este guia resume a configuração validada ao vivo no controlador **Hanwha® HCR-14** (`Rodi S/W v3.003.000.002` / `CLINK.v3.003.000.002`) para conectar qualquer notebook via **Modbus TCP Híbrido na porta `502`**.

---

## 1. Rede e Comportamento Pós-Boot
- **Ligação física:** porta `LAN 1` da controladora → roteador/switch da rede (`192.168.1.0/24` por padrão; IP típico do HCR-14: `192.168.1.104`).
- **Pós-boot:** ao ligar o robô, `ping` e RDP (`3389/TCP`) respondem primeiro; a porta **`502/TCP` só abre alguns segundos depois**, quando o software **Rodi** conclui a inicialização no Teach Pendant.

---

## 2. Configurar o Dispositivo `MODBUS TCP` no Teach Pendant
1. Vá em **`Device Setting` → `MODBUS TCP`**.
2. Crie ou edite o dispositivo (`Edit Device`):
   - **IP Address:** IP IPv4 do **seu notebook** na mesma sub-rede do robô (ex.: `192.168.1.XXX`).
   - **Port:** não existe campo `Port` na interface — o Rodi usa `502` automaticamente.
   - **Slave ID:** **`1`**.
3. Cadastre os 3 sinais de I/O (`Update Frequency: 10 Hz`):

| Nome | Tipo (`Type`) | Address (0-based) | Quantity | Função |
| :--- | :--- | :---: | :---: | :--- |
| `MB_CMD` | `Register Input` (FC `0x04`) | `128` | `16` | Pacote de comando enviado pelo PC (`MB_CMD[0..15]`) |
| `MB_ACK` | `Register Output` (FC `0x03`/`0x06`) | `144` | `1` | Último `seq` concluído pelo robô |
| `MB_STATUS` | `Register Output` (FC `0x03`/`0x06`) | `145` | `1` | `0=OK`, `1=BUSY`, `2=ERR` |

4. **OBRIGATÓRIO:** após criar ou alterar qualquer sinal em `MODBUS I/O`, **reinicie o controlador / Rodi**. Sem reiniciar, o runtime `CLINK` não carrega os sinais e dispara `[CODE 45100] ReferenceError`.

---

## 3. Montar o Programa Receptor no `Programming`
Crie um programa (ex.: `Bridge_Modbus`) com exatamente esta estrutura:
1. Um bloco **`loop`** configurado como **`Always apply`** (infinito).
2. Dentro do `loop`, um bloco **`{/}` (`script` — `javascriptECMA 5`)** com o conteúdo de [`hcr14_modbus_bridge.js`](./hcr14_modbus_bridge.js).
   - *Dica:* é possível importar o `.js` via pendrive USB pelo botão **`File`** no editor `script`.
3. Logo abaixo do bloco `{/}`, ainda dentro do `loop`, um bloco visual **`wait`** de **`0.05 s`** *(obrigatório — sem ele o Rodi dispara `[CODE 45201]`; após validar o funcionamento, você pode testar reduzir para `0.01 s`–`0.02 s` e verificar no dropdown `Update Frequency` do `MODBUS TCP` se o controlador aceita `> 10 Hz` para reduzir ainda mais o tempo entre waypoints)*.
4. Ajuste o slider **`Speed`** na lateral esquerda para **`10%`** nos testes iniciais *(ele multiplica/escala a velocidade enviada pelo Python)*.
5. **Dica de rede para menor latência:** se possível, conecte o notebook ao roteador via **cabo Ethernet** em vez de Wi-Fi 2.4 GHz (reduz jitter e RTT para `< 0.5 ms`).
5. Suba `bridge_server.py` no notebook, confirme que os sinais Modbus ficaram **verdes (`Connected`)** e aperte **Play**.

> **Nota sobre assinaturas ES5 verificadas no Rodi `v3.003`:**
> - `moveLinear('tcp', {"x": ..., "y": ..., "z": ..., "rx": ..., "ry": ..., "rz": ...}, vel, acc, opts)`
> - `moveArc('tcp', viaPoseObj, endPoseObj, vel, acc, 0, 0, {"precisely": true})`
> - `moveJoint([j1, j2, j3, j4, j5, j6], vel, acc, {"precisely": true})`
> - `setGeneralDigitalOutput(ch, booleanState)`
> - `Convert.uInt16ToInt16(val)` — necessário para ler coordenadas/ângulos negativos enviados em complemento de dois (`int16`).

---

## 4. Tabela de Problemas Comuns e Soluções

| Erro / Sintoma | Causa Raiz | Solução |
| :--- | :--- | :--- |
| Porta `502` dá timeout após ligar o robô | Windows sobe RDP (`3389`) antes do Rodi abrir `502` | Aguardar o Rodi carregar totalmente |
| Device fica cinza (`Disconnected`) com `127.0.0.1` ou IP do robô | Cliente Modbus do Rodi não conecta em loopback | Apontar para o IP do notebook rodando `bridge_server.py` |
| Device fica cinza (`Disconnected`) com IP do notebook | Firewall bloqueando entrada TCP `502` (rede `Public` no Windows) ou IP incorreto | Liberar porta `502/TCP` no Firewall (`.\setup_auto.ps1 -ConfigureFirewall`) |
| `[CODE 45100] ReferenceError: MB_CMD is not defined` | Runtime `CLINK` só carrega novos sinais Modbus após reboot | **Reiniciar o controlador/Rodi** |
| `[CODE 45201] Program execution cycle is too short` | `loop (Always apply)` sem espera | Adicionar bloco visual `wait 0.05 s` abaixo do `script` |
| `Timeout (30.0s) aguardando ack_seq` | Programa no Teach Pendant parado | `modbus_transport.py` zera `128..145` automaticamente em timeout; dê Play no programa |
| `SafetyViolationError` em `Z` negativo | Origem `Z = 0` da `Base` pode estar acima da bancada | Validar fisicamente a cota da mesa antes de ajustar `z_min_mm` em `bridge_settings.json` |
| Timeout HTTP em trajetórias > 60 s | Limite `HCR14_HTTP_TIMEOUT = 60.0` | Quebrar rotinas longas em lotes abaixo de ~45 s |
