import os
import sys
import pandas as pd
from flask import Flask, request, jsonify, render_template_string, send_from_directory

# Inicializar aplicación Flask
app = Flask(__name__)

# Definir la ruta de la base de conocimientos
EXCEL_PATH = "dataset_de_cnc.xlsx"
MODEL_FILENAME = "brazo_cnc.glb"
_current_coord_index = 0

def cargar_base_conocimientos():
    """
    Carga y retorna los datos de las pestañas figuras y parametros_experto del archivo Excel.
    """
    if not os.path.exists(EXCEL_PATH):
        raise FileNotFoundError(f"No se encontró el archivo de base de datos {EXCEL_PATH} en el directorio actual.")
    
    # Cargar figuras y parámetros expertos utilizando pandas
    df_figuras = pd.read_excel(EXCEL_PATH, sheet_name="figuras")
    df_parametros = pd.read_excel(EXCEL_PATH, sheet_name="parametros_experto")
    return df_figuras, df_parametros

def planificar_dfs_iterativo(figura, df_figuras):
    """
    Planifica la secuencia de corte del CNC de la figura utilizando un DFS iterativo (LIFO stack).
    Construye un grafo secuencial donde cada punto de la figura en el Excel se conecta al siguiente.
    """
    # Filtrar coordenadas para la figura seleccionada
    df_fig = df_figuras[df_figuras['Figura'].str.lower() == figura.lower()]
    if df_fig.empty:
        return None

    # Asegurar orden secuencial de los puntos en el dataset original
    df_fig = df_fig.sort_values('Pasos_Acumulados')
    
    puntos = []
    for _, row in df_fig.iterrows():
        puntos.append({
            'secuencia': str(row['Vertice_Secuencia']),
            'x': int(row['Coordenada_X']),
            'y': int(row['Coordenada_Y']),
            'operacion': str(row['Operacion_CNC']),
            'paso': int(row['Pasos_Acumulados'])
        })
        
    n = len(puntos)
    if n == 0:
        return []
        
    # Grafo de adyacencia que conecta linealmente los puntos de la figura (0 -> 1 -> 2 -> ... -> n-1)
    # representados como nodos indexados del 0 al n-1.
    grafo = {i: [i+1] for i in range(n-1)}
    
    # Estructura del DFS Iterativo con una Pila LIFO: cada elemento contiene (nodo_actual, camino_acumulado)
    pila = [(0, [0])]
    visitados = set()
    camino_final = []
    
    while pila:
        nodo, camino = pila.pop()  # Pop LIFO
        
        # Si llegamos al nodo final (cierre de la trayectoria)
        if nodo == n - 1:
            camino_final = camino
            break
            
        if nodo not in visitados:
            visitados.add(nodo)
            vecinos = grafo.get(nodo, [])
            for vecino in vecinos:
                if vecino not in visitados:
                    pila.append((vecino, camino + [vecino]))
                    
    # Construir la lista ordenada de coordenadas resultantes de la búsqueda DFS
    coordenadas_resultado = []
    for idx in camino_final:
        coordenadas_resultado.append(puntos[idx])
        
    # Generar la secuencia cronológica detallada de instrucciones de corte CNC
    listado_pasos = []
    for i in range(len(coordenadas_resultado)):
        pt = coordenadas_resultado[i]
        x, y = pt['x'], pt['y']
        op = pt['operacion']
        seq = pt['secuencia']
        
        if i == 0:
            listado_pasos.append(f"Paso 0: Inicio en origen ({x},{y}) | [G00 - Posicionamiento Rápido]")
        else:
            prev_pt = coordenadas_resultado[i-1]
            px, py = prev_pt['x'], prev_pt['y']
            
            if op == 'Traslado_Apagado':
                listado_pasos.append(f"Paso {i}: ({px},{py}) ➔ ({x},{y}) | [G00 - Traslado Rápido (Soplete Apagado)]")
            elif op == 'Encender_Soplete':
                listado_pasos.append(f"Paso {i}: En ({x},{y}) | [M03 - Encendido de Soplete]")
            elif op == 'Corte_Lineal':
                listado_pasos.append(f"Paso {i}: ({px},{py}) ➔ ({x},{y}) | [G01 - Corte Lineal Activo]")
            elif op == 'Apagar_Soplete':
                listado_pasos.append(f"Paso {i}: En ({x},{y}) | [M05 - Apagado de Soplete]")
            else:
                listado_pasos.append(f"Paso {i}: ({px},{py}) ➔ ({x},{y}) | [{op}]")
                
    return {
        "coordenadas": coordenadas_resultado,
        "listado_pasos": listado_pasos
    }

def evaluar_sistema_experto(figura, material, presion_gas, df_parametros):
    """
    Motor de Inferencia del Sistema Experto.
    Valida la presión del gas frente a la presión mínima y evalúa reglas de geometría compleja.
    """
    # Normalizar valores para la comparación case-insensitive
    figura_norm = figura.strip().lower()
    material_norm = material.strip().lower()
    
    # Buscar parámetros del material en la base de conocimientos
    row_material = df_parametros[df_parametros['Material'].str.lower() == material_norm]
    if row_material.empty:
        return {
            "aprobado": False,
            "motivo": f"El material '{material}' no existe en la base de conocimientos."
        }
        
    presion_min = float(row_material.iloc[0]['Presion_Min_Gas'])
    potencia_sugerida = str(row_material.iloc[0]['Potencia_Sugerida'])
    velocidad_sugerida = str(row_material.iloc[0]['Velocidad_Sugerida'])
    
    # Regla 1: Validar si la presión actual es inferior al mínimo requerido
    if presion_gas < presion_min:
        return {
            "aprobado": False,
            "motivo": f"PRESIÓN INSUFICIENTE: La presión ingresada ({presion_gas:.2f} bar) es menor al mínimo requerido para el {material} ({presion_min:.2f} bar). Bloqueo de seguridad activado por riesgo de retroceso de llama.",
            "presion_min": presion_min,
            "presion_actual": presion_gas
        }
        
    # Regla 2: Detectar Geometría Compleja (círculo o estrella) para mitigar inercia
    # Se consulta la fila que corresponde a la figura dentro del parámetro experto
    row_figura = df_parametros[df_parametros['Material'].str.lower() == figura_norm]
    es_compleja = False
    
    if not row_figura.empty:
        fig_compleja_val = str(row_figura.iloc[0]['Figura_Compleja']).strip().lower()
        if fig_compleja_val == 'si':
            es_compleja = True
            # Sobrescribir la velocidad a velocidad de precisión fina para compensar curvas
            velocidad_sugerida = str(row_figura.iloc[0]['Velocidad_Sugerida'])
            
    return {
        "aprobado": True,
        "motivo": "Luz verde: Parámetros validados de forma segura por la base de reglas del HMI.",
        "potencia": potencia_sugerida,
        "velocidad": velocidad_sugerida,
        "geometria_compleja": es_compleja,
        "presion_min": presion_min,
        "presion_actual": presion_gas
    }

# ----------------- PLANTILLA FRONTEND INTEGRADA -----------------
HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>HMI CNC - Panel de Control Industrial</title>
    <!-- Importación de Google Fonts -->
    <link href="https://fonts.googleapis.com/css2?family=Outfit:wght@300;400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
    <style>
        :root {
            --bg-primary: #0f0f13;
            --bg-secondary: #171721;
            --card-bg: rgba(28, 28, 40, 0.7);
            --border-color: rgba(255, 255, 255, 0.08);
            --accent-blue: #00f0ff;
            --accent-green: #00ff88;
            --accent-red: #ff3366;
            --text-primary: #f8fafc;
            --text-secondary: #94a3b8;
            --font-sans: 'Outfit', sans-serif;
            --font-mono: 'JetBrains Mono', monospace;
        }

        * {
            box-sizing: border-box;
            margin: 0;
            padding: 0;
        }

        body {
            background-color: var(--bg-primary);
            background-image: 
                radial-gradient(at 0% 0%, rgba(0, 102, 255, 0.08) 0px, transparent 50%),
                radial-gradient(at 100% 100%, rgba(0, 255, 136, 0.04) 0px, transparent 50%);
            color: var(--text-primary);
            font-family: var(--font-sans);
            min-height: 100vh;
            padding: 20px;
            overflow-x: hidden;
        }

        /* Contenedor Principal */
        .container {
            max-width: 1350px;
            margin: 0 auto;
        }

        /* Encabezado */
        header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            padding: 15px 25px;
            background: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 12px;
            backdrop-filter: blur(10px);
            margin-bottom: 20px;
            box-shadow: 0 4px 20px rgba(0, 0, 0, 0.2);
        }

        .header-title h1 {
            font-size: 24px;
            font-weight: 700;
            letter-spacing: -0.5px;
            background: linear-gradient(90deg, #ffffff, #94a3b8);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }

        .header-title p {
            font-size: 13px;
            color: var(--text-secondary);
            margin-top: 2px;
        }

        .machine-status {
            display: flex;
            align-items: center;
            gap: 10px;
            background: rgba(0, 255, 136, 0.08);
            border: 1px solid rgba(0, 255, 136, 0.2);
            padding: 6px 14px;
            border-radius: 20px;
            font-size: 12px;
            font-weight: 600;
            color: var(--accent-green);
        }

        .status-dot {
            width: 8px;
            height: 8px;
            background-color: var(--accent-green);
            border-radius: 50%;
            box-shadow: 0 0 10px var(--accent-green);
            animation: pulse 1.8s infinite;
        }

        @keyframes pulse {
            0% { transform: scale(0.9); opacity: 0.6; }
            50% { transform: scale(1.1); opacity: 1; box-shadow: 0 0 15px var(--accent-green); }
            100% { transform: scale(0.9); opacity: 0.6; }
        }

        /* Grid de la HMI */
        .dashboard-grid {
            display: grid;
            grid-template-columns: 380px 1fr;
            gap: 20px;
            align-items: start;
        }

        /* Paneles */
        .panel {
            background: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 12px;
            backdrop-filter: blur(10px);
            padding: 24px;
            box-shadow: 0 8px 32px rgba(0, 0, 0, 0.25);
            transition: border-color 0.3s;
        }

        .panel:hover {
            border-color: rgba(255, 255, 255, 0.12);
        }

        .panel-title {
            font-size: 16px;
            font-weight: 600;
            color: var(--text-primary);
            margin-bottom: 20px;
            text-transform: uppercase;
            letter-spacing: 0.5px;
            border-bottom: 1px solid var(--border-color);
            padding-bottom: 8px;
            display: flex;
            align-items: center;
            gap: 8px;
        }

        /* Formularios y Inputs */
        .form-group {
            margin-bottom: 20px;
        }

        label {
            display: block;
            font-size: 12px;
            font-weight: 600;
            text-transform: uppercase;
            color: var(--text-secondary);
            margin-bottom: 8px;
            letter-spacing: 0.5px;
        }

        select {
            width: 100%;
            background: rgba(15, 15, 19, 0.8);
            border: 1px solid var(--border-color);
            border-radius: 8px;
            color: var(--text-primary);
            padding: 12px;
            font-family: var(--font-sans);
            font-size: 14px;
            outline: none;
            cursor: pointer;
            transition: all 0.3s;
        }

        select:focus {
            border-color: var(--accent-blue);
            box-shadow: 0 0 10px rgba(0, 240, 255, 0.15);
        }

        /* Estilizado del Range Slider */
        .slider-container {
            background: rgba(15, 15, 19, 0.6);
            padding: 15px;
            border-radius: 8px;
            border: 1px solid var(--border-color);
        }

        .slider-header {
            display: flex;
            justify-content: space-between;
            font-size: 14px;
            font-weight: 600;
            margin-bottom: 10px;
        }

        .slider-value {
            color: var(--accent-blue);
            font-family: var(--font-mono);
        }

        input[type=range] {
            -webkit-appearance: none;
            width: 100%;
            background: transparent;
        }

        input[type=range]:focus {
            outline: none;
        }

        input[type=range]::-webkit-slider-runnable-track {
            width: 100%;
            height: 6px;
            cursor: pointer;
            background: #27273a;
            border-radius: 3px;
        }

        input[type=range]::-webkit-slider-thumb {
            height: 18px;
            width: 18px;
            border-radius: 50%;
            background: var(--accent-blue);
            cursor: pointer;
            -webkit-appearance: none;
            margin-top: -6px;
            box-shadow: 0 0 8px var(--accent-blue);
            transition: transform 0.1s, background-color 0.2s;
        }

        input[type=range]::-webkit-slider-thumb:hover {
            transform: scale(1.15);
        }

        .slider-limits {
            display: flex;
            justify-content: space-between;
            font-size: 10px;
            color: var(--text-secondary);
            margin-top: 6px;
        }

        /* Botón HMI */
        .btn-planificar {
            width: 100%;
            background: linear-gradient(135deg, #0052d4 0%, #4364f7 50%, #6fb1fc 100%);
            border: none;
            border-radius: 8px;
            color: white;
            padding: 14px;
            font-family: var(--font-sans);
            font-size: 14px;
            font-weight: 700;
            letter-spacing: 0.5px;
            text-transform: uppercase;
            cursor: pointer;
            box-shadow: 0 4px 15px rgba(67, 100, 247, 0.4);
            transition: all 0.3s;
            display: flex;
            justify-content: center;
            align-items: center;
            gap: 10px;
        }

        .btn-planificar:hover {
            transform: translateY(-2px);
            box-shadow: 0 6px 20px rgba(67, 100, 247, 0.55);
            background: linear-gradient(135deg, #0066ff 0%, #4364f7 50%, #8ac1ff 100%);
        }

        .btn-planificar:active {
            transform: translateY(1px);
        }

        /* Panel de Respuesta del Sistema Experto */
        .expert-card {
            margin-top: 20px;
            border-radius: 8px;
            padding: 16px;
            display: none;
            font-size: 14px;
            animation: fadeIn 0.4s ease-out;
        }

        .expert-card.success {
            display: block;
            background: rgba(0, 255, 136, 0.06);
            border: 1px solid rgba(0, 255, 136, 0.3);
            color: #d1fae5;
        }

        .expert-card.error {
            display: block;
            background: rgba(255, 51, 102, 0.06);
            border: 1px solid rgba(255, 51, 102, 0.3);
            color: #ffe4e6;
        }

        .expert-header {
            display: flex;
            align-items: center;
            gap: 8px;
            font-weight: 700;
            text-transform: uppercase;
            font-size: 12px;
            margin-bottom: 8px;
            letter-spacing: 0.5px;
        }

        .expert-card.success .expert-header {
            color: var(--accent-green);
        }

        .expert-card.error .expert-header {
            color: var(--accent-red);
        }

        .expert-params {
            margin-top: 12px;
            background: rgba(0,0,0,0.25);
            border-radius: 6px;
            padding: 12px;
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 8px;
            font-size: 12px;
            border: 1px solid rgba(255,255,255,0.04);
        }

        .param-label {
            color: var(--text-secondary);
        }

        .param-value {
            font-weight: 600;
            color: var(--text-primary);
            text-align: right;
        }

        .complex-badge {
            grid-column: span 2;
            background: rgba(0, 240, 255, 0.12);
            border: 1px solid rgba(0, 240, 255, 0.25);
            color: var(--accent-blue);
            padding: 4px;
            border-radius: 4px;
            text-align: center;
            font-weight: 700;
            margin-top: 4px;
            text-transform: uppercase;
            font-size: 10px;
        }

        /* Sección Derecha (Canvas y Terminal) */
        .main-content {
            display: flex;
            flex-direction: column;
            gap: 20px;
        }

        /* Canvas Wrapper */
        .canvas-container {
            position: relative;
            background: #1e1e24;
            border: 1px solid var(--border-color);
            border-radius: 12px;
            overflow: hidden;
            display: flex;
            justify-content: center;
            align-items: center;
            height: 480px;
            box-shadow: inset 0 0 20px rgba(0, 0, 0, 0.8);
        }

        canvas {
            display: block;
            width: 100%;
            height: 100%;
            background-color: #1e1e24;
        }

        .viewer-hud {
            position: absolute;
            left: 16px;
            bottom: 16px;
            z-index: 2;
            background: rgba(9, 9, 12, 0.72);
            border: 1px solid var(--border-color);
            border-radius: 8px;
            padding: 10px 12px;
            color: var(--text-secondary);
            font-family: var(--font-mono);
            font-size: 11px;
            line-height: 1.5;
            pointer-events: none;
        }

        /* Terminal Console */
        .terminal-panel {
            background: #09090c;
            border: 1px solid var(--border-color);
            border-radius: 12px;
            font-family: var(--font-mono);
            padding: 16px;
            box-shadow: 0 4px 15px rgba(0,0,0,0.4);
        }

        .terminal-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            border-bottom: 1px solid rgba(255,255,255,0.06);
            padding-bottom: 8px;
            margin-bottom: 12px;
            font-size: 11px;
            color: var(--text-secondary);
            text-transform: uppercase;
            letter-spacing: 0.5px;
        }

        .terminal-dots {
            display: flex;
            gap: 5px;
        }

        .dot {
            width: 8px;
            height: 8px;
            border-radius: 50%;
        }

        .dot-red { background: #ef4444; }
        .dot-yellow { background: #f59e0b; }
        .dot-green { background: #10b981; }

        .terminal-body {
            height: 180px;
            overflow-y: auto;
            color: #38bdf8;
            font-size: 13px;
            line-height: 1.5;
            white-space: pre-wrap;
            padding-right: 8px;
        }

        /* Custom scrollbar para la consola */
        .terminal-body::-webkit-scrollbar {
            width: 6px;
        }

        .terminal-body::-webkit-scrollbar-track {
            background: transparent;
        }

        .terminal-body::-webkit-scrollbar-thumb {
            background: #27273a;
            border-radius: 3px;
        }

        .terminal-body::-webkit-scrollbar-thumb:hover {
            background: #3f3f5a;
        }

        @keyframes fadeIn {
            from { opacity: 0; transform: translateY(10px); }
            to { opacity: 1; transform: translateY(0); }
        }

        /* Adaptación Móvil */
        @media (max-width: 1024px) {
            .dashboard-grid {
                grid-template-columns: 1fr;
            }
        }
    </style>
</head>
<body>

<div class="container">
    <!-- Encabezado de la HMI -->
    <header>
        <div class="header-title">
            <h1>HMI CNC - Sistema de Planificación de Corte</h1>
            <p>Controlador Inteligente de Trayectorias y validación de reglas de oxicorte</p>
        </div>
        <div class="machine-status">
            <span class="status-dot"></span>
            <span>SISTEMA ONLINE / CNC CONECTADO</span>
        </div>
    </header>

    <!-- Grid de HMI -->
    <div class="dashboard-grid">
        
        <!-- Panel de Control Izquierdo -->
        <div class="panel">
            <div class="panel-title">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="color: var(--accent-blue)"><rect x="3" y="3" width="18" height="18" rx="2" ry="2"></rect><line x1="9" y1="3" x2="9" y2="21"></line><line x1="15" y1="3" x2="15" y2="21"></line><line x1="3" y1="9" x2="21" y2="9"></line><line x1="3" y1="15" x2="21" y2="15"></line></svg>
                Parámetros Operativos
            </div>
            
            <form id="hmi-form" onsubmit="enviarPlanificacion(event)">
                <!-- Selector de Figura -->
                <div class="form-group">
                    <label for="select-figura">Geometría de Corte</label>
                    <select id="select-figura" name="figura" required>
                        <option value="Cuadrado">Cuadrado (Simple)</option>
                        <option value="Triangulo">Triángulo (Simple)</option>
                        <option value="Rombo">Rombo (Simple)</option>
                        <option value="Circulo">Círculo (Curva Compleja)</option>
                        <option value="Estrella">Estrella (Ángulos Complejos)</option>
                    </select>
                </div>

                <!-- Selector de Material -->
                <div class="form-group">
                    <label for="select-material">Material de la Placa</label>
                    <select id="select-material" name="material" required>
                        <option value="acero">Acero al Carbono</option>
                        <option value="aluminio">Aluminio</option>
                        <option value="madera">Madera prensada (Laser/Soplete)</option>
                    </select>
                </div>

                <!-- Deslizador de Presión de Gas -->
                <div class="form-group">
                    <div class="slider-container">
                        <div class="slider-header">
                            <label style="margin-bottom: 0;">Presión de Gas</label>
                            <span class="slider-value" id="val-presion">5.0 bar</span>
                        </div>
                        <input type="range" id="input-presion" name="presion" min="0.0" max="10.0" step="0.1" value="5.0" oninput="actualizarSlider(this.value)">
                        <div class="slider-limits">
                            <span>0.0 bar (Min)</span>
                            <span>10.0 bar (Max)</span>
                        </div>
                    </div>
                </div>

                <!-- Botón Ejecutar -->
                <button type="submit" class="btn-planificar">
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polygon points="5 3 19 12 5 21 5 3"></polygon></svg>
                    Validar y Planificar
                </button>
            </form>

            <!-- Card Dinámica del Sistema Experto -->
            <div id="expert-card" class="expert-card">
                <div class="expert-header" id="expert-title">
                    <!-- Icono dinámico cargado por JS -->
                    <span></span>
                </div>
                <div id="expert-message" style="line-height: 1.4;"></div>
                
                <div id="expert-params-box" class="expert-params">
                    <span class="param-label">Potencia Sugerida:</span>
                    <span class="param-value" id="res-potencia">-</span>
                    <span class="param-label">Velocidad Corte:</span>
                    <span class="param-value" id="res-velocidad">-</span>
                    <span class="param-label">Presión Requerida:</span>
                    <span class="param-value" id="res-presion-min">-</span>
                    <div class="complex-badge" id="complex-badge">Ajuste de inercia activo</div>
                </div>
            </div>
        </div>

        <!-- Columna Derecha: Canvas y Terminal -->
        <div class="main-content">
            <!-- Contenedor del Canvas -->
            <div class="canvas-container">
                <canvas id="cnc-canvas" width="850" height="480"></canvas>
                <div class="viewer-hud" id="viewer-hud">Cargando visor 3D...</div>
            </div>

            <!-- Panel de Terminal -->
            <div class="terminal-panel">
                <div class="terminal-header">
                    <div class="terminal-dots">
                        <span class="dot dot-red"></span>
                        <span class="dot dot-yellow"></span>
                        <span class="dot dot-green"></span>
                    </div>
                    <span>Registro del Planificador DFS & Comandos G-Code</span>
                    <span style="color: var(--accent-blue); font-weight: bold;">[TERMINAL]</span>
                </div>
                <div class="terminal-body" id="cnc-console">>> HMI CNC cargada. Esperando parámetros operacionales...</div>
            </div>
        </div>

    </div>
</div>

<script src="https://cdn.jsdelivr.net/npm/three@0.128.0/build/three.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/three@0.128.0/examples/js/controls/OrbitControls.js"></script>
<script src="https://cdn.jsdelivr.net/npm/three@0.128.0/examples/js/loaders/GLTFLoader.js"></script>
<script>
    // Visor 3D CNC: usa la distribución clásica de Three.js para ser compatible
    // con navegadores que no soportan import maps o módulos ES modernos.
    const sliderVal = document.getElementById('val-presion');
    const consoleBox = document.getElementById('cnc-console');
    const canvas = document.getElementById('cnc-canvas');
    const viewerHud = document.getElementById('viewer-hud');

    let robotModel = null;
    let targetPosition = null;
    let pollingTimer = null;
    const workScale = 0.03;
    const lerpFactor = 0.08;

    window.actualizarSlider = function actualizarSlider(val) {
        sliderVal.innerText = parseFloat(val).toFixed(1) + ' bar';
    };

    function registrarVisor(mensaje) {
        viewerHud.textContent = mensaje;
        consoleBox.innerHTML += `\n>> [VISOR 3D] ${mensaje}\n`;
        consoleBox.scrollTop = consoleBox.scrollHeight;
    }

    function dependenciasThreeDisponibles() {
        return Boolean(window.THREE && THREE.OrbitControls && THREE.GLTFLoader);
    }

    if (!dependenciasThreeDisponibles()) {
        registrarVisor('No se pudieron cargar Three.js/OrbitControls/GLTFLoader. Verifique conexión a cdn.jsdelivr.net o instale los assets localmente.');
    } else {
        const scene = new THREE.Scene();
        scene.background = new THREE.Color(0x1e1e24);

        const camera = new THREE.PerspectiveCamera(55, 1, 0.1, 1000);
        camera.position.set(5, 5, 7);

        const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false });
        renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
        renderer.outputEncoding = THREE.sRGBEncoding;
        renderer.toneMapping = THREE.ACESFilmicToneMapping;
        renderer.toneMappingExposure = 1.15;

        const controls = new THREE.OrbitControls(camera, renderer.domElement);
        controls.enableDamping = true;
        controls.dampingFactor = 0.08;
        controls.mouseButtons.LEFT = THREE.MOUSE.ROTATE;
        controls.enableZoom = true;
        controls.target.set(2.5, 0, 2.5);

        targetPosition = new THREE.Vector3(0, 0, 0);

        scene.add(new THREE.AmbientLight(0xffffff, 1.2));
        const keyLight = new THREE.DirectionalLight(0xffffff, 4.5);
        keyLight.position.set(6, 10, 4);
        scene.add(keyLight);

        const fillLight = new THREE.DirectionalLight(0x88ccff, 1.4);
        fillLight.position.set(-5, 4, -3);
        scene.add(fillLight);

        const grid = new THREE.GridHelper(12, 24, 0x00f0ff, 0x2f3b4a);
        scene.add(grid);

        const axes = new THREE.AxesHelper(3);
        scene.add(axes);

        const loader = new THREE.GLTFLoader();
        loader.load('/models/brazo_cnc.glb', function onLoad(gltf) {
            robotModel = gltf.scene;
            robotModel.position.copy(targetPosition);
            robotModel.scale.setScalar(1);
            scene.add(robotModel);
            registrarVisor('Modelo GLB cargado. Rotar: clic izquierdo. Zoom: rueda del mouse.');
        }, undefined, function onError(error) {
            registrarVisor(`No se pudo cargar brazo_cnc.glb: ${error.message || error}`);
        });

        function resizeRenderer() {
            const clientWidth = canvas.parentElement.clientWidth;
            const clientHeight = canvas.parentElement.clientHeight;
            renderer.setSize(clientWidth, clientHeight, false);
            camera.aspect = clientWidth / clientHeight;
            camera.updateProjectionMatrix();
        }

        function mapExcelToScene(data) {
            const x = Number(data.x || 0);
            const y = Number(data.y || 0);
            const z = Number(data.z || 0);
            return new THREE.Vector3(x * workScale, z * workScale, y * workScale);
        }

        async function actualizarCoordenadasDesdeExcel() {
            const figura = document.getElementById('select-figura').value;
            const material = document.getElementById('select-material').value;
            const presion = document.getElementById('input-presion').value;
            const params = new URLSearchParams({ figura, material, presion_gas: presion });
            const response = await fetch(`/api/coordenadas?${params.toString()}`);
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            const data = await response.json();
            targetPosition = mapExcelToScene(data);
            viewerHud.textContent = `X:${data.x} Y:${data.y} Z:${data.z} | Gas:${data.presion_gas} bar | ${data.material} | ${data.figura} | Pasos:${data.pasos_motor}`;
        }

        function iniciarPollingCoordenadas() {
            if (pollingTimer) clearInterval(pollingTimer);
            actualizarCoordenadasDesdeExcel().catch(function onError(err) {
                registrarVisor(`API coordenadas: ${err.message}`);
            });
            pollingTimer = setInterval(function poll() {
                actualizarCoordenadasDesdeExcel().catch(function onError(err) {
                    registrarVisor(`API coordenadas: ${err.message}`);
                });
            }, 500);
        }

        function animate() {
            requestAnimationFrame(animate);
            resizeRenderer();
            if (robotModel) robotModel.position.lerp(targetPosition, lerpFactor);
            controls.update();
            renderer.render(scene, camera);
        }

        window.iniciarPollingCoordenadas = iniciarPollingCoordenadas;
        window.addEventListener('resize', resizeRenderer);
        resizeRenderer();
        iniciarPollingCoordenadas();
        animate();
    }

    window.enviarPlanificacion = async function enviarPlanificacion(e) {
        e.preventDefault();
        const figura = document.getElementById('select-figura').value;
        const material = document.getElementById('select-material').value;
        const presion = parseFloat(document.getElementById('input-presion').value);
        consoleBox.innerHTML = `>> Validando Figura: ${figura}, Material: ${material}, Presión: ${presion.toFixed(1)} bar...\n`;

        try {
            const response = await fetch('/api/planificar', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ figura, material, presion_gas: presion })
            });
            const data = await response.json();
            const expertCard = document.getElementById('expert-card');
            const expertTitle = document.getElementById('expert-title');
            const expertMsg = document.getElementById('expert-message');
            const paramsBox = document.getElementById('expert-params-box');

            if (data.aprobado) {
                expertCard.className = 'expert-card success';
                expertTitle.textContent = 'SISTEMA OPERATIVO - LUZ VERDE';
                expertMsg.innerText = data.motivo;
                document.getElementById('res-potencia').innerText = data.potencia;
                document.getElementById('res-velocidad').innerText = data.velocidad;
                document.getElementById('res-presion-min').innerText = `${data.presion_min.toFixed(1)} bar`;
                document.getElementById('complex-badge').style.display = data.geometria_compleja ? 'block' : 'none';
                paramsBox.style.display = 'grid';
                consoleBox.innerHTML += '>> [DFS] Ruta aprobada. El visor 3D leerá /api/coordenadas cada 500ms.\n';
                data.listado_pasos.forEach(function imprimirPaso(paso) { consoleBox.innerHTML += `${paso}\n`; });
                if (typeof window.iniciarPollingCoordenadas === 'function') window.iniciarPollingCoordenadas();
            } else {
                expertCard.className = 'expert-card error';
                expertTitle.textContent = 'ALERTA - BLOQUEO DE SEGURIDAD';
                expertMsg.innerText = data.motivo;
                paramsBox.style.display = 'none';
                consoleBox.innerHTML += `\n>> [ERROR] ${data.motivo}\n`;
            }
            consoleBox.scrollTop = consoleBox.scrollHeight;
        } catch (err) {
            consoleBox.innerHTML += `\n>> [ERROR COMUNICACIÓN] ${err.message}\n`;
        }
    };
</script>
</body>
</html>
"""


def _valor_fila(row, columnas, default=0):
    """
    Obtiene el primer valor disponible de una fila de pandas buscando varios nombres
    de columna posibles. Permite tolerar cambios menores en el Excel.
    """
    for columna in columnas:
        if columna in row and pd.notna(row[columna]):
            return row[columna]
    return default


def construir_payload_coordenada(row, figura, material, presion_gas):
    """
    Normaliza una fila de Excel al contrato JSON que consume el visor 3D.
    """
    return {
        "x": float(_valor_fila(row, ["Coordenada_X", "X", "x"])),
        "y": float(_valor_fila(row, ["Coordenada_Y", "Y", "y"])),
        "z": float(_valor_fila(row, ["Coordenada_Z", "Z", "z"], 0)),
        "presion_gas": float(presion_gas),
        "material": str(material),
        "figura": str(_valor_fila(row, ["Figura", "figura"], figura)),
        "pasos_motor": int(_valor_fila(row, ["Pasos_Acumulados", "Pasos_Motor", "pasos_motor"], 0)),
    }

# ----------------- FLASK ROUTING -----------------

@app.route('/')
def home():
    """
    Sirve la interfaz HMI completa renderizando el template unificado.
    """
    return render_template_string(HTML_TEMPLATE)


@app.route('/models/<path:filename>')
def servir_modelo(filename):
    """
    Sirve modelos 3D exportados desde Meshy AI para el visor Three.js.
    """
    if filename != MODEL_FILENAME:
        return jsonify({"error": "Modelo no encontrado."}), 404
    return send_from_directory(app.root_path, filename)


@app.route('/api/coordenadas')
def obtener_coordenada_actual():
    """
    Envía al frontend la fila actual del Excel como JSON para animar el brazo CNC.
    Cada llamada avanza al siguiente punto de la figura seleccionada, de modo que
    el polling del visor simula una fuente de coordenadas en tiempo real.
    """
    global _current_coord_index

    figura = request.args.get('figura', 'Cuadrado')
    material = request.args.get('material', 'acero')
    presion_gas = request.args.get('presion_gas', 5.0)

    try:
        presion_gas = float(presion_gas)
    except ValueError:
        return jsonify({"error": "presion_gas debe ser un valor numérico."}), 400

    try:
        df_figuras, _ = cargar_base_conocimientos()
        df_figura = df_figuras[df_figuras['Figura'].str.lower() == figura.lower()].sort_values('Pasos_Acumulados')
        if df_figura.empty:
            return jsonify({"error": f"No se encontraron coordenadas para la figura '{figura}'."}), 404

        row = df_figura.iloc[_current_coord_index % len(df_figura)]
        _current_coord_index = (_current_coord_index + 1) % len(df_figura)
        return jsonify(construir_payload_coordenada(row, figura, material, presion_gas))
    except Exception as e:
        return jsonify({"error": f"Error leyendo coordenadas desde Excel: {str(e)}"}), 500

@app.route('/api/planificar', methods=['POST'])
def planificar():
    """
    Endpoint de la API que recibe datos de usuario (figura, material, presion_gas)
    y ejecuta el Sistema Experto y el planificador DFS.
    """
    data = request.get_json()
    if not data:
        return jsonify({"aprobado": False, "motivo": "No se recibieron datos JSON válidos."}), 400
        
    figura = data.get("figura")
    material = data.get("material")
    presion_gas = data.get("presion_gas")
    
    if figura is None or material is None or presion_gas is None:
        return jsonify({"aprobado": False, "motivo": "Faltan parámetros de entrada requeridos."}), 400
        
    try:
        presion_gas = float(presion_gas)
    except ValueError:
        return jsonify({"aprobado": False, "motivo": "Presión de gas debe ser un valor numérico."}), 400
        
    try:
        # Cargar base de datos del archivo Excel
        df_figuras, df_parametros = cargar_base_conocimientos()
        
        # 1. Evaluar el Sistema Experto de Reglas
        resultado_experto = evaluar_sistema_experto(figura, material, presion_gas, df_parametros)
        
        # Si el sistema experto rechaza la operación, se aborta y retorna inmediatamente
        if not resultado_experto["aprobado"]:
            return jsonify({
                "aprobado": False,
                "motivo": resultado_experto["motivo"]
            })
            
        # 2. Si es aprobado, ejecutar el planificador de ruta DFS (LIFO)
        resultado_cnc = planificar_dfs_iterativo(figura, df_figuras)
        if resultado_cnc is None:
            return jsonify({
                "aprobado": False,
                "motivo": f"No se encontraron coordenadas para la figura '{figura}' en el dataset."
            })
            
        # 3. Retornar los resultados unificados de planificación e inferencia
        return jsonify({
            "aprobado": True,
            "motivo": resultado_experto["motivo"],
            "potencia": resultado_experto["potencia"],
            "velocidad": resultado_experto["velocidad"],
            "geometria_compleja": resultado_experto["geometria_compleja"],
            "presion_min": resultado_experto["presion_min"],
            "presion_actual": resultado_experto["presion_actual"],
            "coordenadas": resultado_cnc["coordenadas"],
            "listado_pasos": resultado_cnc["listado_pasos"]
        })
        
    except Exception as e:
        return jsonify({
            "aprobado": False,
            "motivo": f"Error interno del servidor al procesar la planificación: {str(e)}"
        }), 500

# ----------------- MAIN ENTRY POINT -----------------

if __name__ == '__main__':
    print("Iniciando el servidor de HMI CNC en: http://127.0.0.1:5000")
    # Iniciar Flask en modo debug para desarrollo local
    app.run(host='127.0.0.1', port=5000, debug=True)
