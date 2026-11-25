# Freestyle Video Player

Seleccione **Ajustes → Idioma / Language / Язык → Español**. La selección se guarda y se aplica inmediatamente.

1. **Abrir vídeo…** permite elegir una o varias grabaciones. Espacio reproduce/pausa; las flechas desplazan tres segundos. F11 o un doble clic en el vídeo activa la pantalla completa; otro doble clic o Esc vuelve a la ventana.
2. Use **Inicio / Fin** (I / O, o K dos veces) para guardar un fragmento, o **Guardar últimos** (R) para los últimos segundos. Los fragmentos aparecen a la derecha.
3. Con **Voz después del fragmento**, espere a que el micrófono esté listo y diga nombre, truco y descripción opcional. F8 finaliza; Mayús+F8 cancela. **Nota…** abre el texto y los campos sugeridos. El idioma de voz se detecta automáticamente. Abra el selector de micrófono en la fila de notas de voz para actualizar los dispositivos; la selección se guarda.
4. **Notas → Ajustes de notas…** permite elegir los campos obligatorios y un nombre por defecto. Desactive ambos campos obligatorios para exportar sin dictado.
5. **Salto automático → Región y análisis…** analiza la grabación. Seleccione **Siguiente kayakista** e inicie la reproducción para omitir los tramos vacíos. Por defecto se comprueba cada dos segundos. El progreso usa HH:MM:SS; los saltos se reanudan al confirmar la nueva posición tras un desplazamiento manual. Revise los resultados: la espuma puede causar errores de detección.
6. Seleccione fragmentos con Ctrl/Mayús y pulse **Exportar selección…**. Elija una carpeta y siga la tarjeta de progreso. Pulse **Abrir carpeta** cuando termine.
7. Desde 0.9, una sola ventana sirve para una o dos cámaras: cada grabación se abre como sesión de una cámara y **Añadir cámara…** añade el archivo o las partes ordenadas de la segunda cámara a la misma sesión; **Archivo → Nueva sesión de dos cámaras…** empieza con ambas. Los fragmentos guardados con versiones anteriores aparecen al abrir su archivo. La hora de grabación proporciona la alineación inicial; puede corregirla buscando el mismo instante en ambas cámaras. La reproducción y los límites del fragmento son comunes; la exportación crea dos MP4 separados con una nota compartida. En pantalla completa, arrastre el título de la segunda cámara y cambie su tamaño desde la esquina inferior. La sesión conserva la alineación, las partes y la posición del segundo vídeo. [Instrucciones detalladas](MULTICAM.md).

Repita la guía en **Ayuda → Primeros pasos…**. Los atajos se pueden personalizar.

Los instaladores de Windows, macOS Apple Silicon/Intel y Linux incluyen el motor de vídeo y los modelos locales. Las cuatro plataformas superaron sus comprobaciones nativas en GitHub Actions. Consulte [descargas e instalación](DISTRIBUTION.md); inicie sesión en GitHub, descargue el ZIP y extraiga el instalador. El paquete `.deb` y el archivo local para Linux también siguen en `dist/linux-0.7/`.
