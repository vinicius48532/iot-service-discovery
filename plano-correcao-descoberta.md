# Plano de correção: descoberta multicast (CoAP, mDNS, SSDP)

## Instruções para a IA que vai implementar
- Repositório: https://github.com/vinicius48532/iot-service-test (analisado no commit `ea9677d`).
- Ambiente: Alpine Linux em QEMU/GNS3, sem internet na execução; Python >= 3.12; aiocoap 0.4.17, zeroconf 0.154.0, ssdpy 0.4.1.
- Implemente uma fase por vez, mostre o diff e os testes, e espere aprovação.
- Antes de codar cada fase, leia a seção citada da especificação. Se ela contradisser este plano, siga a especificação e avise.
- Não declare "conforme" sem teste ou captura que comprove.

## Requisitos
1. Os três protocolos fazem descoberta por multicast. Nenhum client recebe IP de servidor.
2. IPv4 em tudo. IPv6 só em último caso: se algo for impossível em IPv4, pare, explique e peça aprovação.
3. Scripts continuam autocontidos, sem argumentos de linha de comando, com IP detectado automaticamente.

| Protocolo | Grupo IPv4 | Porta UDP | Referência |
|---|---|---|---|
| CoAP | 224.0.1.187 | 5683 | RFC 7252 (§8, §12.8), RFC 6690, RFC 7641 |
| mDNS / DNS-SD | 224.0.0.251 | 5353 | RFC 6762, RFC 6763 |
| SSDP | 239.255.255.250 | 1900 | UPnP Device Architecture 2.0, cap. 1 e 2 (não há RFC publicada para SSDP) |

Comunicação em grupo CoAP: a RFC 7390 é experimental; consulte também o draft-ietf-core-groupcomm-bis.

## Fase 0: base comum
- Detecção de IP: hoje CoAP tenta várias interfaces, mDNS e SSDP só `eth0`. Usar a mesma lógica nos seis scripts.
- Sem IP válido, encerrar com erro claro (hoje cai em 127.0.0.1 ou 0.0.0.0).
- Todo socket multicast define `IP_MULTICAST_IF` e faz `IP_ADD_MEMBERSHIP` (quando recebe) nesse IP.

## Fase 1: CoAP (prioridade; client e server juntos)
### Transporte IPv4
- Não usar o transporte `udp6` (abre socket AF_INET6).
- Server: `create_server_context(site, bind=(IP, 5683), transports=["simplesocketserver"])`. Esse transporte exige IP específico e não entra em grupos multicast; também não trata erros ICMP (registrar como limitação).
- Client: `create_client_context(transports=["simple6"])` (apesar do nome, funcionou em host sem IPv6).
- Multicast no server: socket IPv4 próprio com `SO_REUSEADDR`, `bind(("224.0.1.187", 5683))` e `IP_ADD_MEMBERSHIP` no IP local. Coexiste com o aiocoap em `IP:5683`. Isso foi testado em um host Linux: requisição NON recebida, resposta saindo de IP:5683 e unicast funcionando.

### server.py
- Remover a porta 5684 e a thread bloqueante; integrar o socket ao asyncio.
- Decodificar com `aiocoap.Message.decode`, em vez de comparar bytes e procurar texto.
- Aceitar apenas NON + GET + `/.well-known/core`. Ignorar o resto em silêncio, sem RST nem erro (§8.1, §8.2). Datagrama malformado não pode derrubar o serviço.
- Resposta: NON, 2.05, **mesmo token**, Message ID novo, Content-Format 40. Hoje os bytes `60 00` viram duas opções Observe.
- Atrasar a resposta por um tempo aleatório dentro do Leisure (§8.2; DEFAULT_LEISURE = 5 s, confirmar em §4.8), sem bloquear o loop.
- Gerar o link-format a partir do `Site` (fonte única; remover `build_link_format`).
- Suportar filtro `?rt=` (RFC 6690 §4); se nada casar, não responder ao multicast.
- Anunciar `/sensor` com o atributo `obs` (RFC 7641 §6).

### client.py
- Enviar NON GET para 224.0.1.187:5683, de porta efêmera, com token aleatório (4 bytes ou mais) e Message ID aleatório; TTL 2.
- Aceitar só respostas decodificáveis, com o mesmo token, 2.05 e Content-Format 40.
- Coletar várias respostas durante uma janela maior que o Leisure (ex.: 7 s), deduplicando por (IP, porta).
- Não usar `ctx.request()` para o multicast: ele devolve uma única resposta.
- Usar IP e porta de origem da resposta nos acessos unicast.
- Substituir `parse_link_header` pelo parser de link-format do aiocoap (`aiocoap/util/linkformat.py`).
- Não bloquear o loop asyncio com `recvfrom`.

## Fase 2: SSDP
O ssdpy responde M-SEARCH com `NOTIFY` em vez de `200 OK`, não envia alive/byebye, ignora MX e não envia `CPFN.UPNP.ORG`.
**Decisão proposta:** substituir o ssdpy por implementação própria com `socket` (stdlib), nos dois lados, e remover a dependência. Escopo: descoberta e descrição; controle e eventos UPnP ficam fora.

### server.py
- Modelo: um root device, sem dispositivos embutidos e sem serviços. Tipo `urn:my-domain:device:myserver:1` (hoje um URN de `service` é usado como `deviceType`). Confirmar em §2.3 que `serviceList` pode ser omitido.
- Responder só M-SEARCH válido: `MAN: "ssdp:discover"`, `ST` e, no multicast, `MX`. Inválidos são ignorados.
- Atraso aleatório entre 0 e MX (MX acima de 5 conta como 5).
- Resposta unicast `HTTP/1.1 200 OK` com `CACHE-CONTROL`, `DATE`, `EXT`, `LOCATION`, `SERVER`, `ST`, `USN`, `BOOTID.UPNP.ORG`, `CONFIGID.UPNP.ORG`.
- `ssdp:all`: 3 respostas neste modelo (`upnp:rootdevice`, `uuid:<id>`, tipo do device). Busca específica: só a correspondente, com o mesmo `ST`.
- USN: `uuid:<id>::upnp:rootdevice`, `uuid:<id>`, `uuid:<id>::<deviceType>`.
- `NOTIFY ssdp:alive` ao iniciar (mesmos 3 alvos), com atraso inicial aleatório, repetição e renovação antes de metade do `max-age` (>= 1800). Conferir cabeçalhos e tempos em §1.2.2.
- `NOTIFY ssdp:byebye` no SIGINT/SIGTERM (§1.2.3).
- `BOOTID` aumenta a cada inicialização; `CONFIGID` muda quando o XML muda.
- XML: namespace `urn:schemas-upnp-org:device-1-0`, `configId`, `specVersion` 2.0, `deviceType`, `friendlyName`, `manufacturer`, `modelName`, `UDN`. Servir só em `/description.xml` (hoje qualquer caminho responde).

### client.py
- M-SEARCH com `HOST`, `MAN`, `MX: 2`, `ST` igual ao tipo do device, `CPFN.UPNP.ORG`; TTL 2; enviar mais de uma vez.
- Esperar pelo menos MX, com prazo total fixo (não timeout de inatividade).
- Aceitar só `HTTP/1.1 200 OK` com `ST` esperado, `USN` e `LOCATION`. Cabeçalhos sem diferenciar maiúsculas.
- Escutar 1900 no grupo para `alive` e `byebye`; manter cache com expiração por `max-age`; tratar mudança de `BOOTID` como reinício.
- Baixar e interpretar o XML (hoje só imprime).

## Fase 3: mDNS
O zeroconf já implementa o protocolo; não reescrever.
- Publisher e browser: `Zeroconf(interfaces=[ip], ip_version=IPVersion.V4Only)`.
- Implementar `update_service` relendo `get_service_info`.
- Tratar `get_service_info` retornando None.
- Nome do serviço: validar `_myservice._tcp` conforme RFC 6763 §7.
- Opcional: o SRV anuncia a porta 8080, mas nada escuta nela; subir um serviço mínimo ou documentar.

## Fase 4: scripts e documentação
- `deploy/alpine/run-server.sh` e `consumer.sh`: remover argumentos ignorados, o laço por IP de servidor no CoAP e o fallback condicionado a IPv6.
- `setup.sh` e `pyproject.toml`: remover ssdpy se a Fase 2 for aprovada.
- Atualizar `README.md`, `services/README.md` e `docs/` (CoAP agora tem multicast; ssdpy; janelas de tempo; filtros de captura).
- `docs/metrics.md`: os atrasos aleatórios (Leisure no CoAP, MX no SSDP, atraso do mDNS) entram no tempo de descoberta. Registrar os valores usados, para a comparação não atribuir esse atraso à rede. M2 e M6 também mudam.

## Critérios de aceite
Testar com consumer e dois servers em máquinas ou namespaces separados, e capturar com tshark.
- [ ] Os três clients acham os dois servers sem receber IPs.
- [ ] Nenhum pacote IPv6 gerado pelos serviços.
- [ ] CoAP: requisição NON para 224.0.1.187:5683; resposta NON, mesmo token, Content-Format 40; sem RST; nada na porta 5684.
- [ ] CoAP: requisição CON em multicast e datagrama malformado não geram resposta.
- [ ] CoAP: GET `/time` e Observe `/sensor` continuam funcionando.
- [ ] SSDP: `200 OK` (não `NOTIFY`) dentro de MX; alive ao subir; byebye ao parar; busca de outro tipo não gera resposta.
- [ ] mDNS: `FOUND` ao subir, `REMOVED` ao parar, atualização refletida.
- [ ] Testes automatizados para os parsers e para as respostas a mensagens inválidas.

## Limites da análise que originou o plano
Testes em um único host, sem IPv6 e sem GNS3. As correções de SSDP e mDNS não foram prototipadas. Parte dos detalhes de `ssdp:alive` e do XML não foi confirmada no texto da especificação.
