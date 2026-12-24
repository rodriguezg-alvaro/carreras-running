# Auditoría de cobertura (paso 8)

> Solo se ha medido en la Comunidad de Madrid. En las demás provincias no hay auditoría de cobertura.

Fecha: 19/12/2026. Dato maestro: 330 carreras (running.life, GoTrail y Sportmaniacs).

## Cómo se ha medido

Se han comparado tres listas de referencia, independientes del scraper, con el dato maestro y con lo que devolvieron las fuentes ese día (`data/raw/`). Las listas están en `data/audit/` y la comparación se repite con:

```bash
python -m carreras.audit --region comunidad-de-madrid data/audit/*.csv
```

Para cada carrera de referencia la herramienta dice si está en el dato maestro (mismo municipio, fecha ±3 días y nombre parecido, o la misma URL), si está con otra fecha, si alguna fuente la devolvió pero el proceso la descartó (con sus distancias, para ver por qué) o si falta. Las filas «dudosa» y «falta» se han revisado a mano; el resultado bruto está en `docs/coverage-detalle.md`.

| Lista | Qué es | Carreras |
|---|---|---|
| `dorsal-pro.csv` | Calendario de la provincia de Madrid de dorsal.pro (desde el 19/12/2026 también es fuente) | 175 |
| `youevent.csv` | Carreras de Madrid en la primera página del calendario de Youevent (hasta el 14/02/2027) | 15 |
| `muestra-municipios.csv` | Muestra manual: búsquedas web de carreras en 11 municipios (Valdemoro, Majadahonda, Torrejón, Pozuelo, Tres Cantos, Las Rozas, Sanse, Coslada…) | 23 |

**No hay calendario oficial con el que comparar**: el Ayuntamiento de Madrid no tiene publicado un PDF vigente (el de datos.madrid.es es de 2025) y madrid.es bloquea las peticiones desde la nube.

## Resultado

Cobertura sobre las carreras dentro del alcance (4,5–42,5 km, en la Comunidad de Madrid, a pie):

| Lista | Dentro del alcance | Las tenemos | Cobertura |
|---|---|---|---|
| dorsal.pro | 164 | 149 | **91 %** |
| Youevent | 14 | 14 | **100 %** |
| Muestra de municipios | 22 | 17 | **77 %** |

Ninguna lista es exhaustiva y las dos primeras son agregadores que, como running.life, se alimentan de lo publicado en internet. La muestra manual es la más exigente porque incluye carreras municipales que no aparecen en los agregadores. **Estimación: entre el 80 y el 90 % de las carreras de la región.**

### Descartes correctos

Ocho carreras de referencia sí llegaron de las fuentes, pero el proceso las descartó con razón: 3 y 4 km (Cross de Sanse, Cross Solidario de San Agustín del Guadalix, carreras familiares), 410 km (Extrem+Dura), una carrera de obstáculos (Spartan) y una vertical de 4 km (Abantos).

### Lo que falta de verdad

| Carrera | Municipio | Referencia | Comentario |
|---|---|---|---|
| **Medio Maratón Las Rozas** (07/03/2027, ~3.000 corredores) | Las Rozas de Madrid | Muestra | No está en running.life ni en dorsal.pro. Es el hueco más grave encontrado |
| Cross Solidario Pinar Cerro del Portillo (noviembre) | Valdemoro | Muestra | Solo en ClubRunning y en la web municipal |
| Carrera Popular Jesús España | Valdemoro | Muestra | Fecha incierta incluso en las fuentes municipales |
| Carrera Popular Día de la Constitución (5 km, 6 de diciembre) | Torrejón de Ardoz | Muestra | Ya se celebró en 2026; la edición de 2027 aún no está anunciada en ningún sitio |
| Carrera Popular Fiestas de Coslada | Coslada | Muestra | Calendario municipal de Coslada (PDF) |
| Trail El Caballero de Ambite, Trail Running de La Lentejada (Zarzalejo), Carrera Churrigueresca (Nuevo Baztán) | Pueblos pequeños | dorsal.pro | Trails de 10–14 km «por confirmar» |
| Carrera Popular Luis Miguel Martín Berlanas, We Run Brunete, Running Pinto, 5K Chinchón Solidaria, Carrera de Primavera de Mejorada | Varios | dorsal.pro | Casi todas con la edición de 2027 «por confirmar» |
| Carrera del Agua, 10 km de Carabanchel, Run Madrid Night (Manzanares el Real), Beer Night Trail Miraflores, Cross Universidad de Alcalá, Trail del Cocido (Robledo de Chavela) | Varios | dorsal.pro | Igual: sin fecha de 2027 |

Casi todo lo que falta son carreras pequeñas cuya próxima edición aún no tiene fecha: running.life las incorporará cuando se anuncien. La excepción es la **Media Maratón de Las Rozas**, que tiene fecha y no aparece en ninguna de nuestras fuentes.

### Problemas de calidad detectados

- **Municipio equivocado en running.life**: la Carrera Solidaria Cáritas Sierra aparece en Madrid (dorsal.pro la sitúa en El Escorial) y la Carrera de las Dehesas en Navacerrada (las Dehesas están en Cercedilla). La validación geográfica no puede detectarlo porque ambos municipios existen.
- **Municipio equivocado en dorsal.pro**: usa barrios de Madrid (Las Tablas, Arroyo del Fresno, Casa de Campo) como municipios y sitúa en «Madrid» carreras de Mataelpino o de Navas del Marqués (Ávila). Si se usa como fuente, su municipio tendrá menos prioridad que el de running.life.
- **Formas cortas de municipios**: «Las Rozas» y «Sanse» no se reconocían. Añadidas a la tabla de alias.

## Inventario de plataformas de inscripción

Enlaces de inscripción de las 330 carreras del dato maestro (solo 83 tienen enlace):

| Plataforma | Carreras | ¿Se puede usar? |
|---|---|---|
| Youevent | 28 | Sí, pero lo que publica de Madrid ya lo tenemos (14/14) |
| RockTheSport | 23 | No: su aviso legal prohíbe extraer datos y el listado sale de `/api/`, prohibido en robots.txt |
| Deporticket | 22 | No: bloqueada desde la nube (Cloudflare) |
| Timinglap | 5 | No: el listado exige iniciar sesión |
| Sportmaniacs | 4 | Ya es fuente |
| e3 Eventos | 1 | Irrelevante |

Toprun, MyChip, Cronochip y RunRunSports, que la SPEC proponía revisar, no tienen calendario de Madrid aprovechable. El detalle está en `docs/sources.md`.

## Recomendaciones

1. ~~Añadir dorsal.pro como fuente~~: hecho el 19/12/2026; aporta 28 carreras que no tenía ninguna otra fuente (ver `docs/sources.md`). Motivo original (agregador, prioridad baja): robots.txt lo permite, sus términos no prohíben la extracción y es HTML sencillo. Aportaría unas 10–15 carreras de pueblos pequeños que running.life aún no tiene, y fechas de referencia para las ediciones «por confirmar». Su municipio debe pesar menos que el de running.life.
2. ~~PDF del Ayuntamiento de Madrid~~: descartado, no hay calendario vigente publicado. Si aparece uno, se descarga a mano a `data/manual/ayto-madrid/` y se escribe su adaptador.
3. **Pedir permiso a ClubRunning y a RockTheSport**. ClubRunning tenía las carreras de Valdemoro que nos faltan; RockTheSport gestiona inscripciones de muchas carreras de Madrid.
4. **Repetir esta auditoría cada trimestre** con una muestra manual nueva: la cobertura de running.life varía según cuándo se anuncian las carreras.
5. **Calendarios municipales**: algunos ayuntamientos (Coslada, Valdemoro) publican su calendario en PDF o en su web. No se pueden automatizar uno a uno, pero sirven para las muestras manuales.
