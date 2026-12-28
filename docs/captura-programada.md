# Captura programada de índices MtR (A3)

Objetivo: juntar historia propia de los índices, porque la API de A3 solo entrega
el valor actual (ver D-014). Cada ejecución captura el valor de cada símbolo y lo
guarda sin modificar. Si el valor no cambió desde la captura anterior, queda como
duplicado y no se guarda de nuevo, así que correr de más no ensucia los datos.

## Qué hay que respetar (manual de buenas prácticas de A3)

- `token/` (login): 1 por día. **Cada ejecución inicia sesión una vez**, por eso se
  programa **una sola ejecución por día**. Hacerlo por hora rompería esa pauta
  (para eso haría falta guardar el token entre ejecuciones; no está hecho).
- I.SOJA, I.MAIZ, I.TRIGO: como máximo 1 request por minuto cada uno.
- I.CCL: 3 por día. I.RFX20: 1 por día al cierre. No están en esta tarea.

## Horario elegido

18:00 de lunes a viernes, hora de la PC. **Es una elección práctica, no un dato
confirmado:** el único valor real visto (I.SOJA del 2026-12-23) tenía
`mdEntryDateTime` 20:01 UTC, o sea 17:01 en Buenos Aires, pero no se confirmó el
horario de cierre de la rueda. Revisar el log los primeros días y ajustar.

## Antes de programarlo

- La PC tiene que estar encendida y con tu sesión abierta a esa hora.
- Docker Desktop tiene que estar corriendo (la base vive ahí). Si no lo está, la
  ejecución falla y queda anotado en el log; no se pierde nada.
- `MTR_USERNAME` y `MTR_PASSWORD` en el `.env`, y la captura manual funcionando.

## Registrar la tarea (PowerShell)

**Estos comandos no fueron probados en Windows por quien los escribió.** Si fallan,
copiar el mensaje de error.

```powershell
$repo = "C:\Users\Administrator\Documents\AgroTerminalArgentina"
$accion = New-ScheduledTaskAction `
  -Execute "$repo\.venv\Scripts\python.exe" `
  -Argument "-m app.scripts.import_mtr I.SOJA I.MAIZ I.TRIGO --log-file ..\data\logs\capture_mtr.log" `
  -WorkingDirectory "$repo\backend"
$disparador = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 6:00PM
$opciones = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
Register-ScheduledTask -TaskName "AgroTerminal captura MtR" -Action $accion -Trigger $disparador -Settings $opciones -Description "Captura diaria de indices MtR (A3)"
```

`-StartWhenAvailable` hace que, si la PC estaba apagada a las 18:00, la tarea corra
apenas se pueda.

## Probarla y ver el resultado

```powershell
Start-ScheduledTask -TaskName "AgroTerminal captura MtR"
Start-Sleep -Seconds 20
Get-Content .\data\logs\capture_mtr.log -Tail 20
```

Cada línea del log lleva la hora UTC. Una captura buena muestra una línea por
símbolo con `lote N succeeded` y, al final, `Resumen: 3 de 3 símbolos capturados`.
Si un símbolo falla (por ejemplo, un permiso que falta), los demás se capturan igual
y el resumen dice cuál falló. Si falla la autenticación o la base, se corta todo.

El log está en `data\logs\`, que Git ignora (`*.log`).

## Desactivarla

```powershell
Unregister-ScheduledTask -TaskName "AgroTerminal captura MtR" -Confirm:$false
```
