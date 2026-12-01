# Guía de uso del MT5 Bot

> **Aviso:** es un programa educativo. Ninguna estrategia ni validación garantiza
> ganancias futuras. Úselo siempre primero en **simulación** y en una **cuenta demo**.

Las capturas de esta guía se hicieron con el programa real funcionando contra un
MetaTrader 5 **simulado** (precios ficticios con tendencias marcadas). Sirven para
aprender a leer cada pantalla; **sus números serán distintos** (con datos reales los
Profit Factor suelen ser bastante más bajos que en estos ejemplos).

## Índice

1. [Antes de empezar](#1-antes-de-empezar)
2. [El Centro de control de un vistazo](#2-el-centro-de-control-de-un-vistazo)
3. [Pestaña Operación](#3-pestaña-operación)
4. [Laboratorio: encontrar qué operar (paso a paso)](#4-laboratorio-encontrar-qué-operar-paso-a-paso)
5. [Explorador](#5-explorador)
6. [Estadísticas](#6-estadísticas)
7. [Configuración general](#7-configuración-general)
8. [Rutina recomendada](#8-rutina-recomendada)
9. [Problemas frecuentes](#9-problemas-frecuentes)
10. [Glosario](#10-glosario)

---

## 1. Antes de empezar

1. **MetaTrader 5** instalado, abierto e iniciado en una **cuenta DEMO**, con el botón
   **Algo Trading** activado (en verde).
2. **Python 3.10 o superior**. Al instalarlo, marque *Add python.exe to PATH*.
3. Copie la carpeta del programa (por ejemplo `C:\MT5Bot\`) y haga **doble clic en
   `start_bot.bat`**. La primera vez instala lo que falte (tarda unos minutos);
   después abre MetaTrader 5 si estaba cerrado y el **Centro de control**.

Todo se maneja desde el Centro de control: no hace falta editar archivos. El PC debe
quedarse **encendido** (sin suspensión) mientras quiera que los bots operen.

---

## 2. El Centro de control de un vistazo

| Pestaña | Para qué sirve |
|---|---|
| **Operación** | Ver y manejar los símbolos que operan: iniciar, detener, editar, gráfico, diagnóstico |
| **Laboratorio** | Probar muchas combinaciones (símbolo × timeframe × estrategia) y quedarse con las que validan |
| **Explorador** | Revisar categorías enteras del bróker cada cierto tiempo y **proponer** símbolos nuevos |
| **Estadísticas** | Resultados **reales** de los bots: curva, PF real frente al de validación |
| **Configuración general** | Lo común a todos los símbolos: riesgo, horario, noticias, tema, copias… |

Conceptos que verá en todas partes:

* **Símbolo / perfil:** cada fila de la tabla es un bot independiente (símbolo +
  timeframe + estrategia), con su propio *magic number*.
* **Simulación / REAL:** en simulación el bot calcula todo y anota lo que *habría*
  hecho, sin enviar órdenes. En REAL envía órdenes a la cuenta (por defecto solo se
  permite si la cuenta es **demo**).
* **Validación:** antes de operar, el bot busca parámetros con un algoritmo genético
  y los prueba con datos que **no** usó para buscarlos (*walk-forward*). Si no pasan,
  no opera ("Sin parámetros") y lo reintenta solo cada 6 h.

---

## 3. Pestaña Operación

![Pestaña Operación](img/guia/02_operacion.png)

En el ejemplo hay 6 símbolos en marcha: XAUUSD en **REAL** (cuenta demo) con una
compra abierta que va ganando +47,16; GBPUSD, GER40 y US500 **operando** en
simulación (esperan su señal); EURUSD y USDJPY **sin parámetros** (la validación los
descartó; lo reintentan solos cada 6 h).

**Arriba, cuatro tarjetas:**

* **Cuenta:** equity y balance (cuenta demo).
* **Resultado de hoy:** % del día de las operaciones de los bots (en rojo si es
  negativo) y el límite de pérdida diaria. Si se alcanza, **todos** los bots dejan de
  abrir operaciones hasta el día siguiente.
* **Posiciones abiertas:** cuántas hay frente al máximo permitido entre todos los
  símbolos, y su resultado abierto.
* **Bots:** cuántos están en marcha, cuántos en REAL y las **operaciones por semana
  esperadas** (suma de lo que mostró la validación de cada símbolo).

**La tabla** (una fila por símbolo):

| Columna | Qué significa | Cómo se usa |
|---|---|---|
| **Activo** | Sí/No: si se inicia con *Iniciar activos* | **Clic** para cambiarlo |
| **Modo** | Simulación o REAL | **Clic** para cambiarlo (se aplica al instante) |
| **Estado** | Operando · Sin parámetros (reintentará) · Pausado · Detenido… | — |
| **Posición / Result.** | Posición abierta y su resultado (fila en rojo si pierde) | — |
| **Validación** | Aceptado/Descartado y PF de validación | — |

Doble clic en una fila = **Editar…**.

**A la derecha, el detalle del símbolo seleccionado:** qué está esperando ("esperando
cierre por encima de…"), la posición abierta, la última vela, los parámetros, la
frecuencia esperada, la próxima noticia que le afecta, la próxima búsqueda de
parámetros y, si hay posición, las **operaciones parecidas** del backtest (ver
[3.6](#36-operaciones-parecidas-solo-informativo)).

**Botones:**

| Botón | Qué hace |
|---|---|
| **+ Añadir símbolos…** | Buscador de símbolos del bróker ([3.3](#33-añadir-símbolos-buscador)) |
| **Iniciar activos / Detener todos** | Arranca o para todos los marcados como *Activo* |
| **Gráfico…** | Velas con indicadores y operaciones ([3.2](#32-gráfico-de-velas)) |
| **Diagnóstico…** | Comprueba noticias, correlación y estado interno ([3.5](#35-diagnóstico)) |
| **Cerrar posiciones de los bots…** | Emergencia: cierra todas las posiciones de los bots |
| **Iniciar / Detener** | Solo el símbolo seleccionado |
| **Editar…** | Ajustes propios del símbolo ([3.4](#34-editar-un-símbolo)) |
| **Reiniciar (re-evoluciona)** | Lo reinicia buscando parámetros **nuevos** (no lo use una y otra vez: ver [9](#9-problemas-frecuentes)) |
| **Operación de prueba…** | Abre una orden real de prueba en la demo ([3.7](#37-operación-de-prueba)) |
| **Eliminar** | Borra el símbolo |

### 3.1 Log y Evolución

Debajo del detalle hay dos sub-pestañas. **Log** muestra lo que hace el bot en vivo
(los números negativos en rojo). **Evolución** muestra el resultado de la última
búsqueda de parámetros:

![Evolución](img/guia/03_evolucion.png)

* **Veredicto** (verde = aceptado; naranja = descartado, con el motivo).
* **Parámetros** elegidos (por ejemplo "Media de tendencia 120 velas").
* **Métricas** de entrenamiento y de validación: Profit Factor, operaciones, % de
  acierto, beneficio neto, drawdown en pérdidas medias, **estabilidad** (cómo rinden
  valores vecinos) y **Monte Carlo** (probabilidad de acabar en pérdidas y peor
  drawdown esperable).
* **Historial** de búsquedas anteriores.

### 3.2 Gráfico de velas

![Gráfico de velas](img/guia/04_grafico.png)

* Las **líneas** son las de la estrategia (medias, bandas, máximos/mínimos).
* **Triángulos huecos** = operaciones que habría hecho el **backtest** con los
  parámetros actuales; **rellenos** = operaciones **reales** del bot.
  Azul = compra, naranja = venta. El cuadrado de salida es verde o rojo según el
  resultado, y la línea une entrada y salida.
* **Rueda del ratón** = zoom; **arrastrar** = moverse en el tiempo; **pasar el ratón**
  por una vela muestra sus precios y, si una operación entra o sale ahí, su resultado y
  el motivo de salida (TP, SL, SL movido, señal contraria, sin avance…).
* Arriba: resumen del backtest en esas velas (operaciones, PF, acierto, drawdown).

Úselo para entender **qué hace** cada estrategia: ¿entra en rupturas reales o en
falsas? ¿Los SL saltan justo antes de que el precio vaya a favor?

### 3.3 Añadir símbolos (buscador)

![Buscador de símbolos](img/guia/06_buscador.png)

Escriba en inglés o español (`oro`, `plata`, `nasdaq`, `dax`, `bitcoin`, `eur`…),
filtre por categoría o tipo, seleccione uno o varios (Ctrl/Mayús + clic), elija
timeframe, estrategia y *Simulación*, y pulse **Crear**. El spread máximo de cada
símbolo se ajusta solo a ~2,5 veces su spread actual.

> Consejo: en lugar de adivinar la estrategia, añada los símbolos desde el
> **Laboratorio** (sección 4): allí verá cuál valida.

### 3.4 Editar un símbolo

![Editar símbolo](img/guia/07_editar.png)

* **Timeframe y estrategia** (con *auto* el bot prueba las 5 y opera la mejor validada).
* **Gestión de la salida:** *La general* o una propia para este símbolo (solo SL/TP,
  break-even, trailing o dejar correr). El Laboratorio puede decirle cuál valida mejor.
* **Spread máximo:** si el spread supera este valor, no abre. *Ajustar con MT5* lo
  calcula solo.
* **Activo** y **Simulación**.
* **Acciones:** horario de la sesión, no entrar al principio, cerrar antes del cierre,
  comisión propia, solo compras.

### 3.5 Diagnóstico

![Diagnóstico](img/guia/05_diagnostico.png)

Comprueba lo que no se ve en pantalla. Pulse **Copiar informe** para pegarlo en un
mensaje si necesita ayuda.

* **Calendario de noticias:** si se descargó, las próximas noticias que pausan sus
  símbolos y qué símbolo está **ahora** en pausa.
* **Correlación:** qué símbolos se mueven juntos y qué compras/ventas quedarían
  bloqueadas con las posiciones abiertas.
* **Estado interno de cada bot:** de dónde salen sus parámetros (búsqueda nueva,
  reutilizados, conservados), próxima búsqueda, revisión con velas nuevas, riesgo
  adaptativo, noticias y **señales bloqueadas con su motivo**. Si un bot está sin
  parámetros, muestra el motivo exacto del descarte.

### 3.6 Operaciones parecidas (solo informativo)

Con una posición abierta, el detalle compara su situación con el historial. En la
captura de la sección 3 aparece:

> Operaciones parecidas en el backtest (BUY #1501, vela 13, +0,60R): solo 11 casos:
> sin base para sacar conclusiones

Es decir, la compra lleva 13 velas abierta y va ganando 0,6 veces lo que arriesga;
en el backtest solo hubo 11 operaciones en una situación parecida, demasiado pocas.
Con 15 casos o más se vería algo así:

> … 64 casos · 58 % acabaron ganando · resultado medio si se mantiene +0,35R
> (cerrar ahora +0,60R)

que se lee: "de las operaciones que estaban así, el 58 % terminó en positivo y de
media acabaron en +0,35R; cerrar ahora daría +0,60R". **No actúa**: es para entender
la situación, no una orden.

### 3.7 Operación de prueba

![Operación de prueba](img/guia/08_prueba.png)

Abre una orden **real en la cuenta demo** con el lote mínimo, SL y TP por ATR, y la
cierra sola tras los minutos indicados. Sirve para comprobar que las órdenes se
ejecutan sin esperar a una señal. Se niega si la cuenta no es demo.

### 3.8 Cuentas y símbolos (cambiar de cuenta o de bróker)

Use **un solo conjunto de bots** en varias cuentas (por ejemplo, una demo de
Pepperstone y una real de NextTrade). En cada bróker un activo puede llamarse
distinto: el S&P 500 es `US500` en uno y `SPX500` en otro; el oro, `XAUUSD` o `GOLD`;
el euro-dólar, `EURUSD` o `EURUSD.a`. Cada bot **recuerda qué símbolo usa en cada
cuenta**.

**Para cambiar de cuenta:**

1. Pulse **Detener todos**.
2. En MetaTrader 5 inicie sesión en la otra cuenta.
3. En la pestaña Operación pulse **Cuentas…**.

![Cuentas y símbolos: cuenta nueva](img/guia/22_cuentas.png)

La tabla muestra, para cada bot, el símbolo actual y el que usará en esta cuenta:

| Estado | Qué significa |
|---|---|
| **Sin cambios / Mismo símbolo** | Ya estaba adaptado o el nombre es igual |
| **Equivalente** | Encontró el mismo activo con otro nombre (columna *Cómo se encontró*) |
| **Elegir (doble clic)** | Hay varios candidatos (p. ej. `EURUSD.a` y `EURUSD.m`): doble clic y elija |
| **No existe: se desactivará** | Este bróker no tiene ese activo: el bot se desactiva **solo en esta cuenta** |
| **Spread actual > máximo** | Revise el spread máximo del bot en esta cuenta |

4. Escriba un **nombre** para la cuenta (p. ej. "NextTrade real") y pulse
   **Aplicar a los bots**. Para las cuentas nuevas, el spread máximo se calcula con el
   spread actual ×2,5 (casilla debajo de la tabla).
5. Pulse **Iniciar activos**.

![Cuentas y símbolos: ya adaptado](img/guia/23_cuentas_aplicado.png)

Al **volver** a la cuenta anterior repita los pasos: recupera exactamente lo que
tenía allí (símbolos, spreads y los bots que había desactivado).

**Agregar otra cuenta:** inicie sesión en ella en MT5, abra **Cuentas…** y pulse
**Aplicar a los bots**. En *Cuentas registradas* puede **renombrar** o **quitar** cuentas.

**Si se olvida del asistente:** al iniciarse, cada bot se adapta solo si la
equivalencia es segura (lo avisa en el log). Si hay dudas o el activo no existe en la
cuenta, **no opera** y el motivo aparece en la tabla de la pestaña Operación.

**Si cambia de cuenta con los bots en marcha**, cada bot lo detecta y **se detiene**
sin tocar las posiciones (las de la cuenta anterior siguen con su SL/TP).

**Parámetros:** si la cuenta nueva es de **otro bróker**, cada bot vuelve a buscar
sus parámetros con los datos de ese bróker (tarda unos minutos al iniciarse): los
precios y spreads no son idénticos entre brókers.

---

## 4. Laboratorio: encontrar qué operar (paso a paso)

El Laboratorio hace, para muchas combinaciones a la vez, **exactamente** lo mismo que
hace un bot al arrancar: busca parámetros y los valida. Así sabe **antes** de activar
un símbolo si tiene algo que ofrecer, qué estrategia y timeframe le van mejor y cuántas
operaciones por semana cabe esperar.

### 4.1 Paso 1: elegir qué analizar

![Configurar el Laboratorio](img/guia/10_lab_configurar.png)

1. **Símbolos:** *Añadir…* abre el buscador; *Mis símbolos* carga los que ya tiene;
   *Quitar* elimina los seleccionados. En el ejemplo: EURUSD, GBPUSD, USDJPY, XAUUSD,
   US500 y GER40.
2. **Timeframes:** M15 y H1 son un buen punto de partida. M5 da más operaciones pero
   más ruido y más peso del spread; H4 muy pocas.
3. **Estrategias:** déjelas todas marcadas la primera vez.
4. **Comparar gestión de la salida:** evalúa además cada combinación con *solo SL/TP*,
   *trailing* y *dejar correr* (tarda el triple). Úselo en un segundo paso, sobre las
   combinaciones que ya le interesan ([4.6](#46-paso-6-opcional-comparar-la-gestión-de-la-salida)).
5. **Velas de historial:** cuántas velas se usan (por defecto las de la configuración
   general). Más velas = resultados más fiables pero más lento.

Pulse **Analizar**. El ejemplo son 6 símbolos × 2 timeframes × 5 estrategias = **60
combinaciones**. Si pasan de 60, el programa le avisa de que puede tardar.

### 4.2 Paso 2: esperar

![Laboratorio analizando](img/guia/11_lab_progreso.png)

Los resultados aparecen según terminan (usa varios procesos en paralelo). La barra y
el texto de abajo a la izquierda indican el avance. *Detener* cancela lo pendiente.

### 4.3 Paso 3: leer los resultados

![Resultados del Laboratorio](img/guia/12_lab_resultados.png)

Primero las **válidas** (en verde), ordenadas por calidad (PF de validación con
suficientes operaciones). Qué significa cada columna:

| Columna | Qué es | Qué mirar |
|---|---|---|
| **Válida** | Superó toda la validación | Solo active las "Sí" |
| **PF valid.** | Profit Factor en datos **no usados** para buscar (ganancias / pérdidas) | > 1 gana; 1,3–2 es razonable con datos reales |
| **Op. valid.** | Operaciones en esa validación | **Lo más importante**: < 15 es poca muestra |
| **Ventanas +** | Tramos de validación con PF ≥ 1 (de 3) | 3/3 mejor que 2/3 |
| **PF entreno** | PF en los datos usados para buscar | Si es muy superior al de validación, sospeche. **10,00** = no tuvo ni una pérdida: casi siempre sobreajuste |
| **% acierto** | Operaciones ganadoras en validación | Depende de la estrategia; no la juzgue sola |
| **Op./sem.** | Frecuencia esperada | Para saber cuánto esperará entre operaciones |
| **Salida** | Gestión de la salida evaluada | "general" si no se comparó |
| **Motivo** | Por qué se descartó | Ver tabla de motivos abajo |

**Ejemplos reales de la captura:**

| Combinación | PF valid. / Op. | Ventanas | PF entreno | Lectura |
|---|---|---|---|---|
| **XAUUSD M15 Retroceso** | 5,00 / 19 | 3/3 | 7,51 | **Buena candidata**: casi 20 operaciones, 3/3 ventanas y ~21 op./semana |
| **XAUUSD M15 Ruptura** | 4,93 / 18 | 3/3 | 10,00 | Buena, pero el PF entreno 10,00 indica que en entrenamiento no perdió nunca: vigílela |
| **GER40 M15 Ruptura** | 2,78 / 20 | 3/3 | 10,00 | Muestra correcta; PF más modesto y creíble |
| **USDJPY M15 Retroceso** | 2,25 / 21 | 3/3 | 9,88 | Buena muestra y frecuencia alta (23,6/sem.) |
| **US500 H1 Ruptura** | 7,52 / 11 | 2/3 | 9,99 | **Cuidado**: PF espectacular con solo 11 operaciones. Puede ser suerte |
| **GER40 M15 Compresión** | 9,89 / 11 | 3/3 | 10,00 | Igual: pocas operaciones y entrenamiento "perfecto" |
| **GBPUSD H1 Ruptura** | 1,61 / 11 | 2/3 | 1,51 | Modesta y con poca muestra: mejor dejarla en simulación |

**Motivos de descarte más habituales:**

| Motivo | Significa |
|---|---|
| *PF out-of-sample X < mínimo 1,00* | En validación perdió dinero |
| *PF out-of-sample X < 0,80 × PF in-sample* | En validación rindió mucho peor que en entrenamiento: parámetros demasiado ajustados al pasado (ej.: USDJPY M15 Ruptura, 1,95 frente a 3,83) |
| *parámetros frágiles* | Solo funcionan con los valores exactos; con valores parecidos pierden (ej.: USDJPY M15 Cruce) |
| *solo N de 3 ventanas con PF ≥ 1* | Ganó en un tramo y perdió en los otros: inestable |
| *pocas operaciones* | No hay muestra suficiente para juzgar |

### 4.4 Paso 4: ordenar por frecuencia (si quiere operar más a menudo)

![Ordenar por frecuencia](img/guia/13_lab_frecuencia.png)

*Ordenar por: Frecuencia* pone primero las válidas que más operan. El resumen de abajo
suma las operaciones por semana de todas las aceptadas.

### 4.5 Paso 5: elegir y activar

![Selección de combinaciones](img/guia/14_lab_seleccion.png)

**Criterios para elegir** (en este orden):

1. **Válida = Sí** y **Op. valid. ≥ 15–20**.
2. **Ventanas 3/3** mejor que 2/3.
3. **PF entreno no exageradamente mayor** que el de validación.
4. **Una combinación por símbolo**: varias estrategias del mismo símbolo se bloquean
   entre ellas por el control de correlación.
5. **Pocas por grupo correlacionado**: índices de EE. UU. (US500, US30, NAS100, US2000)
   se mueven juntos; oro y plata también. Con *Máx. posiciones correlacionadas = 1*,
   activar tres índices no da tres veces más operaciones.

En el ejemplo se seleccionaron (Ctrl + clic) **XAUUSD M15 Retroceso** y **GER40 M15
Ruptura**. Pulse **Activar seleccionados (en simulación)**:

![Combinaciones activadas](img/guia/15_lab_activadas.png)

Se crean como símbolos nuevos (abajo en la tabla, *Detenido*, en **Simulación**).
Pulse **Iniciar** en cada uno o **Iniciar activos**. Al arrancar, cada bot repite la
búsqueda con los datos más recientes y la validación; normalmente vuelve a aceptar.

### 4.6 Paso 6 (opcional): comparar la gestión de la salida

![Comparar salidas](img/guia/16_lab_salidas.png)

Marque **Comparar gestión de la salida**, deje solo los símbolos/estrategias que le
interesan y **Analizar**. Cada combinación aparece tres veces (columna **Salida**):

* **Solo SL/TP:** la operación termina en el SL o en el TP.
* **Trailing:** el SL sigue al precio a cierta distancia.
* **Dejar correr:** cerca del TP y con la tendencia a favor, amplía el TP y pasa a
  trailing (no corta las subidas grandes).

Compare **PF valid.**, **Op. valid.** y ventanas entre las tres filas de la misma
combinación. En la captura (XAUUSD y US500 en H1, estrategias Ruptura y Compresión):

| Combinación | Solo SL/TP | Trailing | Dejar correr |
|---|---|---|---|
| US500 H1 Compresión | 2,01 / 11 op. (2/3) | **7,21 / 10 op.** (2/3) | 2,91 / 11 op. (3/3) |
| XAUUSD H1 Compresión | descartada (1,98 / 12) | 2,09 / 14 op. (2/3) | 2,43 / 9 op. (2/3) |
| XAUUSD H1 Ruptura | 2,80 / 6 op. | 2,58 / 8 op. | 6,85 / 6 op. (3/3) |

Lectura: en US500 Compresión el trailing destaca, pero con 10 operaciones; *dejar
correr* tiene un PF menor con 3/3 ventanas. En XAUUSD Compresión, *solo SL/TP* ni
siquiera valida y las otras dos sí: la gestión de la salida importa. En XAUUSD Ruptura
hay tan pocas operaciones (6–8) que no conviene sacar conclusiones. Si activa una fila, el símbolo se crea **con esa salida** (visible en
*Editar… → Gestión de la salida*). Como orientación, en pruebas con series simuladas
con tendencia, *trailing* y *dejar correr* mejoraron el PF de validación mediano
(2,2–2,3 frente a 1,8); con datos reales puede ser distinto, por eso se compara.

### 4.7 Lo que NO conviene hacer

* Elegir solo por el PF más alto: mire siempre **Op. valid.**
* Repetir *Analizar* hasta que algo salga válido: con datos casi iguales, eso es
  quedarse con la suerte.
* Activar en REAL directamente: primero simulación unos días y compare en
  **Estadísticas**.
* Bajar los mínimos de validación para que "salga algo".

---

## 5. Explorador

![Explorador](img/guia/17_explorador.png)

Es un Laboratorio automático: revisa **categorías enteras** del bróker cada N minutos
(60 por defecto) y **propone** las combinaciones que superan una validación **más
exigente** (PF ≥ 1,2, ≥ 15 operaciones, ≥ 2 op./semana) en **varias exploraciones
seguidas** (2 por defecto). Nunca crea símbolos ni opera por su cuenta.

En el ejemplo se exploraron *Indices* y *Metals* en H1. En la segunda exploración
**NAS100 H1 Ruptura** (PF 4,34 con 20 operaciones, 3/3 ventanas) quedó confirmada
(2x) y se propuso, con un aviso emergente; *NAS100 H1 Retroceso* y *US30 H1 Ruptura*
siguen **en observación** (1 de 2).

1. **Cargar** y marque categorías (Forex, Indices, Metals…) o subcategorías.
2. Elija timeframes y estrategias.
3. **Explorar ahora** o marque *Explorar automáticamente* y **Guardar configuración**.
4. **En observación:** aceptadas en una exploración, esperando confirmarse. Una
   confirmación solo cuenta si desde la anterior se cerró al menos una vela nueva
   (1 h en H1), así que repetir *Explorar ahora* enseguida no confirma nada.
   **Propuestas:** confirmadas. Seleccione y **Activar seleccionadas (en simulación)**,
   o **Descartar** las que no quiera ver más. También puede activar filas de
   *En observación*: el programa le avisará de que aún no están confirmadas.
5. El resumen encima de *Propuestas* indica cuántos símbolos y combinaciones se
   evaluaron y cuántos se omitieron (por spread alto, sin datos…).

---

## 6. Estadísticas

![Estadísticas](img/guia/18_estadisticas.png)

Pulse **Actualizar desde MT5** (7, 30, 90 o 365 días). Muestra las operaciones
**reales** cerradas por los bots:

* **Curva** del resultado acumulado (tramos en rojo cuando el acumulado es negativo).
* Por símbolo: operaciones, % de acierto, **PF real** frente a **PF de validación**,
  resultado (fila en rojo si es negativo), drawdown y una **valoración**.
* Con menos de 10 operaciones dirá "muestra pequeña: aún no es concluyente". Si con
  10+ operaciones el PF real es mucho menor que el de validación, la estrategia
  funciona peor en vivo: es el momento de pausarla o revisarla.

---

## 7. Configuración general

![Configuración general](img/guia/19_configuracion.png)

Pulse **Guardar configuración** tras cambiar algo; los bots en marcha lo aplican sin
reiniciar.

| Grupo | Lo más importante |
|---|---|
| **Riesgo** | % de riesgo por operación (1 %), pérdida diaria máxima (3 %), posiciones a la vez entre todos los símbolos (3) |
| **Horario y salidas** | Horario del servidor, gestión de la salida general, cerrar tras N velas, cerrar si tras N velas pierde, cerrar con la señal contraria, operaciones por semana deseadas |
| **Cuenta, inicio y avisos** | Solo cuenta DEMO, iniciar con Windows, Telegram |
| **Actualización y apariencia** | Tema claro/oscuro, cada cuánto se actualizan precios y resultados (5 s), revisión del mercado (60 s), calendario (6 h) |
| **Noticias y correlación** | Pausa por noticias (impacto, minutos antes/después), proteger o cerrar posiciones antes de la noticia, control de correlación |
| **Riesgo adaptativo y copias** | Reducir el riesgo tras pérdidas seguidas; copias de seguridad (crear, restaurar, abrir carpeta) |

**Opciones avanzadas** (botón *+ Mostrar opciones avanzadas*):

![Opciones avanzadas](img/guia/20_config_avanzada.png)

Evolución (velas, población, generaciones), validación (ventanas, mínimos de PF y de
operaciones, parámetros frágiles, drawdown), ejecución (SL/TP fijos, trailing,
dejar correr) y seguimiento (pausa por rendimiento, re-evolución, reintentos,
revisión de parámetros). **No las cambie sin motivo**: los valores por defecto son
prudentes.

**Modo oscuro:** *Tema de la ventana = oscuro* y Guardar.

![Modo oscuro](img/guia/21_oscuro.png)

---

## 8. Rutina recomendada

**La primera vez**

1. Configuración general: revise el riesgo (1 % por operación es prudente) y deje
   *Solo cuenta DEMO* marcado.
2. Laboratorio con 6–10 símbolos que le interesen, M15 y H1, todas las estrategias.
3. Active en simulación las 4–6 mejores según los criterios de [4.5](#45-paso-5-elegir-y-activar).
4. *Iniciar activos* y deje el PC encendido.

**Cada día (2 minutos)**

* Mire las tarjetas y la tabla. Los "Sin parámetros" se reintentan solos.
* Si algo le extraña, **Diagnóstico…**.

**Cada semana**

* **Estadísticas** (30 días): ¿el PF real acompaña al de validación?
* Pase a **REAL** (clic en *Modo*) solo los símbolos con 10–20 operaciones en
  simulación que se comporten como esperaba.
* Si quiere más símbolos: Laboratorio o Explorador.

---

## 9. Problemas frecuentes

| Problema | Causa probable y solución |
|---|---|
| **"Sin parámetros (reintentará)"** | La validación descartó la búsqueda. El bot sigue en marcha y busca de nuevo cada 6 h. Mire el motivo en *Evolución* o en *Diagnóstico*. Si un símbolo nunca valida, pruebe otros timeframes/estrategias en el Laboratorio o desactívelo |
| **Está "Operando" pero no abre** | Espera su señal. Mire *Frecuencia esperada* en el detalle y "señales bloqueadas" (noticia, correlación, spread, horario, límite de posiciones) |
| **"spread alto"** | El spread supera el máximo del símbolo: *Editar… → Ajustar con MT5* |
| **Señal "tardía"** | El bot arrancó con la vela ya avanzada; no entra tarde a propósito |
| **"Sin calendario" en el Diagnóstico** | El PC no descarga el calendario de noticias (antivirus/firewall/internet). Sin calendario no se pausa nada |
| **¿Uso "Reiniciar (re-evoluciona)"?** | Solo tras cambiar algo (timeframe, estrategia, historial) o si han pasado días. Pulsarlo repetidamente es buscar hasta que "salga" por suerte |
| **Muchos símbolos sin parámetros tras actualizar** | Si cambió la forma de buscar, al arrancar el bot conserva los últimos parámetros aceptados mientras sigan funcionando |
| **Cambié a una cuenta REAL u otro bróker** | Detenga los bots y use **Cuentas…** ([3.8](#38-cuentas-y-símbolos-cambiar-de-cuenta-o-de-bróker)): adapta los símbolos de cada bot. Laboratorio, Explorador, gráfico, estadísticas y diagnóstico funcionan con cualquier cuenta (solo leen datos). Los bots **no arrancan** en una cuenta REAL mientras esté marcado *Solo cuenta DEMO*. Con otro bróker pulse *Cargar* en el Explorador para leer sus categorías. *Probar conexión* indica si la cuenta es DEMO o REAL |
| **"Tiene varios equivalentes" / "no existe en esta cuenta"** | El bot no sabe qué símbolo usar en la cuenta conectada: **Cuentas…** y elija con doble clic (o déjelo desactivado en esa cuenta) |
| **Quiero volver a una configuración anterior** | Configuración general → *Restaurar…* (detenga antes los bots) |

---

## 10. Glosario

| Término | Significado |
|---|---|
| **Profit Factor (PF)** | Ganancias brutas / pérdidas brutas. 1 = ni gana ni pierde; 1,5 = gana 1,5 por cada 1 que pierde |
| **Validación / walk-forward** | Probar los parámetros en datos que no se usaron para encontrarlos, en 3 tramos sucesivos |
| **Ventanas +** | Cuántos de esos tramos ganaron |
| **Sobreajuste** | Parámetros que "memorizan" el pasado y no funcionan después |
| **ATR** | Movimiento medio de una vela; SL y TP se miden en múltiplos de ATR |
| **R** | Una vez el riesgo de la operación (la distancia al SL inicial) |
| **Drawdown** | Peor caída desde un máximo. "En pérdidas medias" ≈ veces el riesgo por operación |
| **Magic number** | Número que identifica las órdenes de cada bot en MT5 |
| **Spread** | Diferencia entre precio de compra y de venta: el coste de cada operación |
| **Simulación** | El bot calcula todo pero no envía órdenes |
