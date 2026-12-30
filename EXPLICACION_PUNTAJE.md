# Cómo puntúa horario-uc (y qué lo mueve)

Resumen para conversar cambios. Los pesos están en `config_sem3.yaml` →
`pesos:` (y `banners:`, `robustez:`). Cambiar un número y regenerar la página:

```
python visualizar.py --config config_sem3.yaml --data-dir data/2026-1 --semestre 2026-1 --out horarios_sem3.html
```

## 1. Reglas duras (no son puntaje: descartan combinaciones)

- **Topes**: según las reglas de la Escuela de Ingeniería. Cátedra, laboratorio
  y taller no pueden toparse. Ayudantías y terreno sí, salvo las ayudantías de
  cursos MAT. El lab de IIC1103 no se controla. `puede_topar` agrega permisos a
  mano (hoy: los LAB de MAT1620/1630/1640).
- **Campus**: solo San Joaquín, o secciones online.
- **Cupos**: en modo banners, la sección debe tener ≥ 5 % de probabilidad de
  tener cupo cuando llega tu banner.

## 2. Qué suma y qué resta

"Invisible" = ayudantías y labs de MAT: no cuentan para ventanas, módulo 1,
almuerzo, días libres ni extremos (sí cuentan para topes).

| Componente | Qué cuenta | Peso | Ejemplo |
|---|---|---|---|
| `ventanas` | Módulos libres entre la primera y la última clase de cada día (el almuerzo no cuenta) | −3 c/u | Clase en módulo 2 y 4 el lunes = 1 ventana = −3 |
| `catedras_pegadas` | Pares de cátedras seguidas el mismo día | +2 c/u | Cátedra 2 y 3 el martes = +2 |
| `dia_libre` | Días deseados sin clases (`dias_libres_deseados: [V]`) | +5 | Viernes libre = +5 |
| `modulo_1` | Días con clase a las 08:20 | −3 c/día | |
| `almuerzo_entremedio` | Días con clases antes **y** después del almuerzo | −2 c/día | |
| `trivial_extremos` | El ramo "trivial" (FG/teológico) queda primero o último del día | +2 c/u | FG último del martes y jueves = +4 |
| `riesgo_cupos` | Secciones con ≤ 5 cupos esperados | −2 c/u | |
| `robustez` | Probabilidad de que **todas** las secciones tengan cupo en tu banner (0 a 1) | ×10 | 100 % = +10, 50 % = +5 |
| `respaldo` | En ramos coordinados, otras secciones del mismo ramo que también calzan (máx. 3 por ramo) | +1 c/u | Si se cae tu MAT1630, hay alternativas |
| `asistencia` | BuscaRamos: +1 opcional, −1 obligatoria (pesa menos con pocas reseñas) | ×2 | |
| `carga` | BuscaRamos: horas/semana sobre la mediana | −0.5 por hora | |
| `dificultad` | BuscaRamos: +1 baja, 0 media, −1 alta | ×1.5 | |
| `opinion` | BuscaRamos: % de reseñas positivas sobre la mediana | ×3 | |
| `profes_preferidos` / `profes_evitar` | Listas en el config (hoy vacías) | +2 / −2 | |
| `facilidad` | Puntaje 0–10 por sección (`facilidad.json`, aún no existe) | ×3 | |

Las reseñas se "encogen": con *n* reseñas pesan n/(n+3). Una sola reseña pesa 25 %.

## 3. Qué es lo que más mueve el puntaje (medido)

Semestre 3, datos 2026-1, simulando el banner 15: 132.834 combinaciones posibles. En una
muestra de 3.300 (las 300 mejores + 3.000 al azar), cuánto varía cada componente:

| Componente | Rango | Variación (desv.) | Ventaja de las 300 mejores sobre el promedio |
|---|---|---|---|
| **ventanas** | −30 a 0 | **4.9** | **+7.1** |
| **robustez** | 0.1 a 10 | **3.5** | +2.9 |
| **modulo_1** | −12 a 0 | **3.0** | **+5.1** |
| dia_libre | 0 a 5 | 2.4 | +1.9 |
| catedras_pegadas | 0 a 10 | 2.1 | +2.5 |
| almuerzo_entremedio | −6 a −2 | 1.5 | +1.5 |
| trivial_extremos | 0 a 4 | 1.3 | ~0 |
| respaldo | 6 a 12 | 1.3 | +0.7 |
| riesgo_cupos | −6 a 0 | 1.2 | +1.0 |
| carga / asistencia / opinión / dificultad | — | < 1 | < 1 |

Total: de −25 a +35 (desv. 11).

**Lectura:**
1. Lo que define un buen horario es **no tener ventanas** y **no tener clases a
   las 08:20**. Las mejores opciones ganan sobre todo por eso.
2. La **robustez** pesa harto cuando hay secciones con riesgo de llenarse.
3. **BuscaRamos casi no cambia nada** en el semestre 3: MAT, FIS e IEE son las
   mismas siglas en todas las opciones, así que solo varía el FG. Si quieres
   que importe más (por ejemplo, evitar FG con asistencia obligatoria), hay
   que subir esos pesos.
4. `trivial_extremos` casi no separa las mejores del resto.

## 4. Preguntas abiertas para decidir

- ¿Ventana −3 está bien, o una ventana de 1 módulo te da lo mismo y solo
  molestan las largas? (Se podría penalizar más las de 2+ módulos.)
- ¿Clases a las 08:20 −3 por día, o es casi inaceptable (−8)?
- ¿Viernes libre +5 vale más que, por ejemplo, 2 ventanas?
- ¿Cuánto vale la seguridad de cupos? (`robustez: 10`: una opción con 50 %
  pierde 5 puntos frente a una con 100 %.)
- ¿Asistencia obligatoria en un FG es grave? (Hoy −2 como máximo.)
- ¿Profes a preferir o evitar? (listas vacías hoy.)
- Supuestos del modelo de banners a revisar: 85 % de Ingeniería entre los
  banners 8 y 16; secciones llenas = demanda 1.25 × cupos; aún no considera
  las vacantes reservadas por carrera.
