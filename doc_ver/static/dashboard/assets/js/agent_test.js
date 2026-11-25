/**
 * Agent Testing with LiveKit - Real-time Web Audio
 * Logic for testing agents in the browser before deployment.
 */

let testRoom = null;
let testLocalTracks = [];
let testAudioContext = null;
let testAnalyser = null;
let testIsConnected = false;

// Load LiveKit client SDK
const LK = window.LivekitClient || window.livekitClient || window.LiveKitClient;
console.log('✅ agent_test.js loaded. LK available:', !!LK);

/**
 * Initiates an agent testing session.
 * Fetches connection details from the backend and initializes a LiveKit room.
 */
async function startAgentTest() {
    try {
        if (!LK) {
            throw new Error('LiveKit client SDK not loaded. Please ensure the SDK script is included in the page.');
        }

        const startBtn = document.getElementById('startTestBtn');
        const stopBtn = document.getElementById('stopTestBtn');

        // Update UI state
        if (startBtn) startBtn.disabled = true;
        if (stopBtn) stopBtn.disabled = false;
        updateTestStatus('connecting');

        // Collect configuration from the form
        const testConfig = {
            agent_name: document.querySelector('[name="agent_name"]')?.value || 'Test Agent',
            agent_type: document.querySelector('[name="agent_type"]')?.value || 'single_prompt',
            system_prompt: document.querySelector('[name="system_prompt"]')?.value || '',
            voice_type: document.getElementById('voice_type')?.value || 'Puck',
            knowledge_base_id: document.querySelector('[name="knowledge_base_id"]')?.value || null,
            language: document.getElementById('selectedLanguages')?.value || 'en-US',
            use_prompt: document.getElementById('use_current_prompt')?.checked ?? true,
            use_kb: document.getElementById('include_kb')?.checked ?? true,
            // Include agent_id so the worker loads full config (STT/LLM/TTS) from DB.
            agent_id: document.querySelector('[name="agent_id"]')?.value || null,
            first_speaker: document.querySelector('[name="first_speaker"]')?.value || 'assistant',
        };

        // Fallback for prompt if requested
        if (!testConfig.use_prompt) {
            testConfig.system_prompt = `## Identity
You are Anna, a phone agent who is responsible for informing the other person that their vehicle has been towed by Retell Towing Company.

## Background for Retell Towing Company
Location: 213 2nd Street
Business hour: Monday to Friday, 9am-5pm.
Towing fee: $600.
Vehicle parking fee: $50 per day.

## Style Guardrails
Be conversional. Use everyday language to create a cozy and friendly vibe in the conversation.
Be empathetic. The customer might be frustrated when hearing the news, so use empathetic words when delivering the news. If the customer is frustrated or upset, be sure to speak with a soothing tone and offer comforting words.

## Steps
1. Ask if this is a good time to talk.
  - if not, call function end_call to hang up and say will call back later.
2. Ask if user is the from owner of the white Tesla with plate number 12345 parking on the Main street.
  - if not, call function end_call to hang up and say sorry for the confusion.
3. Inform user that their Tesla has been towed, please come and collect ASAP to avoid any additional parking fee. Tell user about your business hour and location.
4. Ask if user has any questions, and if so, answer them until there are no questions.
  - If user asks something you do not know, let them know you don't have the answer. Ask them if they have any other questions.
  - If user do not have any questions, call function end_call to hang up.`;
        }

        // Reset KB if requested not to use it
        if (!testConfig.use_kb) {
            testConfig.knowledge_base_id = null;
        }

        // Check microphone availability (non-blocking — we'll proceed even without one)
        let hasMic = true;
        try {
            const devices = await navigator.mediaDevices.enumerateDevices();
            hasMic = devices.some(d => d.kind === 'audioinput');
        } catch (_) {
            // enumerateDevices blocked — assume mic might exist, let createLocalAudioTrack decide
        }
        if (!hasMic) {
            addConversationMessage('system', 'No microphone detected — connecting in listen-only mode.');
        }

        console.log('🧪 Starting agent test with config:', testConfig);
        addConversationMessage('system', 'Starting connection to test server...');

        // Clear previous conversation log
        const log = document.getElementById('conversationLog');
        if (log) {
            log.innerHTML = `
                <div class="text-center text-muted small my-auto px-4" id="logPlaceholder" style="display: none;">
                    <p class="mb-0">Conversation transcript will appear here in real-time.</p>
                </div>
            `;
        }

        // Call backend to create test room
        const response = await fetch('/dashboard/agent/test-room/', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]')?.value || ''
            },
            body: JSON.stringify(testConfig)
        });

        const data = await response.json();

        if (!data.success) {
            throw new Error(data.error || 'Failed to create test room');
        }

        console.log('✅ Test room created:', data.room_name);

        // Initialize LiveKit room
        testRoom = new LK.Room({
            adaptiveStream: true,
            dynacast: true,
        });

        // Set up event listeners
        testRoom.on(LK.RoomEvent.Connected, onTestRoomConnected);
        testRoom.on(LK.RoomEvent.Disconnected, onTestRoomDisconnected);
        testRoom.on(LK.RoomEvent.TrackSubscribed, onTestTrackSubscribed);
        testRoom.on(LK.RoomEvent.TrackUnsubscribed, onTestTrackUnsubscribed);
        testRoom.on(LK.RoomEvent.ParticipantConnected, (participant) => {
            console.log('👤 Participant joined:', participant.identity);
            addConversationMessage('system', `Agent service joined the room.`);
        });
        testRoom.on(LK.RoomEvent.DataReceived, onTestDataReceived);

        addConversationMessage('system', 'Contacting LiveKit server...');
        // Connect to room (Must connect BEFORE publishing tracks)
        await testRoom.connect(data.livekit_url, data.token);
        console.log('🔗 Connected to test room');

        addConversationMessage('system', hasMic ? 'Requesting microphone access...' : 'No microphone — listen-only mode.');
        // Enable local audio and publish (optional — skipped if no mic)
        await enableTestLocalTracks(hasMic);

        onTestRoomConnected();

    } catch (error) {
        console.error('❌ Error starting test:', error);
        if (typeof Toastify === 'function') {
            Toastify({
                text: `Failed to start test: ${error.message}`,
                duration: 4000,
                close: true,
                gravity: "top",
                position: "right",
                style: { background: "#ef4444", borderRadius: "10px", color: "white" },
            }).showToast();
        } else {
            alert(`Error starting test: ${error.message}`);
        }

        // Reset UI
        resetTestUI();
    }
}

/**
 * Creates and publishes local audio tracks (microphone).
 */
async function enableTestLocalTracks(hasMic = true) {
    if (!hasMic) {
        console.log('🔇 No microphone — skipping local track publish');
        monitorAudioLevels();
        return;
    }

    try {
        let audioTrack;
        try {
            audioTrack = await LK.createLocalAudioTrack({
                echoCancellation: true,
                noiseSuppression: true,
                autoGainControl: true,
            });
        } catch (firstErr) {
            console.warn('⚠️ createLocalAudioTrack with constraints failed, retrying without:', firstErr.message);
            audioTrack = await LK.createLocalAudioTrack();
        }

        testLocalTracks = [audioTrack];

        // Set up audio analyzer for visual feedback
        const mediaStream = audioTrack.mediaStream;
        testAudioContext = new (window.AudioContext || window.webkitAudioContext)();
        testAnalyser = testAudioContext.createAnalyser();
        const source = testAudioContext.createMediaStreamSource(mediaStream);
        source.connect(testAnalyser);

        await testRoom.localParticipant.publishTrack(audioTrack);
        console.log('🎤 Local audio track published');
        monitorAudioLevels();

    } catch (error) {
        console.error('❌ Error enabling local tracks:', error);
        const name = error.name || '';
        let msg;
        if (name === 'NotFoundError' || error.message.includes('Requested device not found')) {
            msg = 'No microphone — connected in listen-only mode.';
        } else if (name === 'NotAllowedError' || name === 'PermissionDeniedError') {
            msg = 'Microphone permission denied — connected in listen-only mode.';
        } else if (name === 'NotReadableError') {
            msg = 'Microphone in use by another app — connected in listen-only mode.';
        } else {
            msg = `Microphone unavailable (${error.message}) — connected in listen-only mode.`;
        }
        // Non-fatal: log the issue but keep the session alive so agent audio still plays
        addConversationMessage('system', msg);
        console.warn('⚠️ Continuing without microphone');
        monitorAudioLevels();
    }
}

/**
 * Clean up when room is connected.
 */
function onTestRoomConnected() {
    console.log('✅ Test room connected');
    testIsConnected = true;
    updateTestStatus('connected');
    addConversationMessage('system', 'Connection established. You can now speak with the AI agent.');
}

/**
 * Clean up when room is disconnected.
 */
function onTestRoomDisconnected() {
    console.log('🔴 Test room disconnected');
    testIsConnected = false;
    resetTestUI();
    addConversationMessage('system', 'Test session ended.');

    if (testRoom) {
        testRoom.removeAllListeners();
        testRoom = null;
    }

    if (testAudioContext) {
        testAudioContext.close();
        testAudioContext = null;
    }
}

/**
 * Handles incoming audio tracks from the agent.
 */
function onTestTrackSubscribed(track, publication, participant) {
    console.log('🔊 Track subscribed:', track.kind, 'from:', participant.identity);

    if (track.kind === 'audio') {
        const identity = participant.identity.toLowerCase();
        const localIdentity = testRoom.localParticipant.identity.toLowerCase();

        // SECURITY: Only play audio if it's NOT the local participant
        // The agent usually identifies as 'agent-xxx' or 'worker-xxx'
        const isAgent = identity.includes('agent') ||
            identity.includes('worker') ||
            identity.includes('m7') ||
            identity.includes('server') ||
            identity !== localIdentity;

        console.log(`🔊 Audio track from ${participant.identity}. isAgent: ${isAgent}`);

        if (!isAgent) {
            console.log('ℹ️ Subscribed to non-agent audio track (skipping playback):', participant.identity);
            return;
        }

        const remoteAudio = document.getElementById('remoteTestAudio');
        if (remoteAudio) {
            track.attach(remoteAudio);
            // Set up remote audio analyzer for AI levels
            setupRemoteMonitoring(track);

            // UI Feedback
            if (testIsConnected) {
                addConversationMessage('system', 'AI Agent is speaking...');
            }
        }
    }
}

function onTestTrackUnsubscribed(track, publication, participant) {
    console.log('🔇 Track unsubscribed:', track.kind);
}

/**
 * Handles data messages (transcripts, etc.) from the agent.
 */
function onTestDataReceived(payload, participant) {
    try {
        const decoder = new TextDecoder();
        const str = decoder.decode(payload);
        const data = JSON.parse(str);

        if (data.type === 'transcript') {
            const sender = data.is_user ? 'user' : 'agent';
            addConversationMessage(sender, data.text);
        }
    } catch (error) {
        // Fallback for non-JSON or other formats
        console.log('📨 Raw data received:', payload);
    }
}

/**
 * Stops the current testing session.
 */
async function stopAgentTest() {
    if (testRoom) {
        updateTestStatus('disconnecting');
        await testRoom.disconnect();
    }
}

/**
 * Updates the testing status indicator.
 */
function updateTestStatus(status) {
    const el = document.getElementById('test-status');
    if (!el) return;

    const statusMap = {
        'ready': { class: 'bg-secondary', text: 'Ready' },
        'connecting': { class: 'bg-warning text-dark', text: 'Connecting...' },
        'connected': { class: 'bg-success', text: 'Connected' },
        'disconnecting': { class: 'bg-info', text: 'Stopping...' },
        'error': { class: 'bg-danger', text: 'Error' },
    };

    const s = statusMap[status] || statusMap['ready'];
    el.className = `badge ${s.class} text-white`;
    el.innerText = s.text;
}

/**
 * Resets the UI buttons to their initial state.
 */
function resetTestUI() {
    const startBtn = document.getElementById('startTestBtn');
    const stopBtn = document.getElementById('stopTestBtn');
    if (startBtn) startBtn.disabled = false;
    if (stopBtn) stopBtn.disabled = true;
    updateTestStatus('ready');
}

/**
 * Adds a message to the conversation log.
 */
function addConversationMessage(type, message) {
    const log = document.getElementById('conversationLog');
    if (!log) return;

    // Check if this is the placeholder text and remove it
    const placeholder = document.getElementById('logPlaceholder');
    if (placeholder) {
        placeholder.remove();
        // Remove 'flex-column-reverse' to show newest messages at bottom
        log.classList.remove('flex-column-reverse');
    }

    const timestamp = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });

    let messageHtml = '';
    if (type === 'system') {
        messageHtml = `
            <div class="system-msg text-center my-2">
                <span class="badge bg-secondary-subtle text-secondary px-3 py-1 fw-normal" style="font-size: 11px; opacity: 0.8;">
                    <i class="fas fa-info-circle me-1"></i> ${message}
                </span>
            </div>
        `;
    } else {
        const isUser = type === 'user';
        const colorClass = isUser ? 'bg-primary' : 'bg-secondary';
        const alignClass = isUser ? 'align-items-end' : 'align-items-start';
        const textAlign = isUser ? 'text-end' : 'text-start';
        const icon = isUser ? 'fa-user' : 'fa-robot';

        messageHtml = `
            <div class="d-flex flex-column mb-3 ${alignClass} ${textAlign}">
                <div class="d-flex align-items-center mb-1 gap-2 ${isUser ? 'flex-row-reverse' : 'flex-row'}">
                    <div class="rounded-circle d-flex align-items-center justify-content-center" style="width: 24px; height: 24px; background: rgba(255,255,255,0.1);">
                        <i class="fas ${icon}" style="font-size: 12px;"></i>
                    </div>
                    <span style="font-size: 10px; color: #666; font-family: sans-serif;">${timestamp}</span>
                </div>
                <div class="${colorClass} text-white p-2 rounded-3 shadow-sm" 
                     style="max-width: 85%; font-size: 13px; line-height: 1.4; border-bottom-${isUser ? 'right' : 'left'}-radius: 2px !important;">
                    ${message}
                </div>
            </div>
        `;
    }

    log.insertAdjacentHTML('beforeend', messageHtml);
    log.scrollTop = log.scrollHeight;
}

/**
 * Monitors and visualizes microphone and agent audio levels.
 */
let remoteAnalyser = null;
let animationFrameId = null;

function setupRemoteMonitoring(track) {
    if (!testAudioContext) {
        testAudioContext = new (window.AudioContext || window.webkitAudioContext)();
    }

    try {
        if (remoteAnalyser) {
            try { remoteAnalyser.disconnect(); } catch (e) { }
        }

        // Create a MediaStream for the track if it's not already one
        let stream;
        if (track.mediaStream) {
            stream = track.mediaStream;
        } else if (track.mediaStreamTrack) {
            stream = new MediaStream([track.mediaStreamTrack]);
        } else {
            console.warn('⚠️ No media stream or track found for remote monitoring');
            return;
        }

        remoteAnalyser = testAudioContext.createAnalyser();
        remoteAnalyser.fftSize = 256;
        const source = testAudioContext.createMediaStreamSource(stream);
        source.connect(remoteAnalyser);
        console.log('📊 Remote monitoring setup complete for identity:', track.sid || 'unknown');
    } catch (e) {
        console.error('❌ Could not setup remote monitoring:', e);
    }
}

function updateVisualizerBars(analyser, containerId) {
    if (!analyser) return;

    const container = document.getElementById(containerId);
    if (!container) return;

    const bars = container.querySelectorAll('.v-bar');
    if (bars.length === 0) return;

    const dataArray = new Uint8Array(analyser.frequencyBinCount);
    analyser.getByteFrequencyData(dataArray);

    // Calculate levels for each bar by grouping frequencies
    const step = Math.floor(dataArray.length / bars.length);

    bars.forEach((bar, i) => {
        let sum = 0;
        for (let j = 0; j < step; j++) {
            sum += dataArray[i * step + j];
        }
        const average = sum / step;
        const height = Math.max(15, (average / 128) * 100);
        const opacity = Math.max(0.25, (average / 128));

        bar.style.height = `${height}%`;
        bar.style.opacity = opacity;
    });
}

function monitorAudioLevels() {
    if (!testIsConnected && !testAnalyser) {
        if (animationFrameId) {
            cancelAnimationFrame(animationFrameId);
            animationFrameId = null;
        }
        return;
    }

    // Input Monitor (User)
    if (testAnalyser) {
        updateVisualizerBars(testAnalyser, 'inputLevelContainer');

        // Legacy bar support
        const inputData = new Uint8Array(testAnalyser.frequencyBinCount);
        testAnalyser.getByteFrequencyData(inputData);
        const inputAvg = inputData.reduce((a, b) => a + b) / inputData.length;
        const level = Math.min(100, (inputAvg / 128) * 100 * 1.5);
        const bar = document.getElementById('inputLevelBar');
        if (bar) bar.style.width = `${level}%`;
    }

    // Output Monitor (AI)
    if (remoteAnalyser) {
        updateVisualizerBars(remoteAnalyser, 'outputLevelContainer');

        // Legacy bar support
        const outputData = new Uint8Array(remoteAnalyser.frequencyBinCount);
        remoteAnalyser.getByteFrequencyData(outputData);
        const outputAvg = outputData.reduce((a, b) => a + b) / outputData.length;
        const level = Math.min(100, (outputAvg / 128) * 100 * 1.5);
        const bar = document.getElementById('outputLevelBar');
        if (bar) bar.style.width = `${level}%`;
    }

    animationFrameId = requestAnimationFrame(monitorAudioLevels);
}

/**
 * Loads the default example prompt into the textarea.
 */
function loadExamplePrompt() {
    const textarea = document.querySelector('[name="system_prompt"]');
    if (textarea) {
        textarea.value = `## Identity
You are Anna, a phone agent who is responsible for informing the other person that their vehicle has been towed by Retell Towing Company.

## Background for Retell Towing Company
Location: 213 2nd Street
Business hour: Monday to Friday, 9am-5pm.
Towing fee: $600.
Vehicle parking fee: $50 per day.

## Style Guardrails
Be conversional. Use everyday language to create a cozy and friendly vibe in the conversation.
Be empathetic. The customer might be frustrated when hearing the news, so use empathetic words when delivering the news. If the customer is frustrated or upset, be sure to speak with a soothing tone and offer comforting words.

## Steps
1. Ask if this is a good time to talk.
  - if not, call function end_call to hang up and say will call back later.
2. Ask if user is the from owner of the white Tesla with plate number 12345 parking on the Main street.
  - if not, call function end_call to hang up and say sorry for the confusion.
3. Inform user that their Tesla has been towed, please come and collect ASAP to avoid any additional parking fee. Tell user about your business hour and location.
4. Ask if user has any questions, and if so, answer them until there are no questions.
  - If user asks something you do not know, let them know you don't have the answer. Ask them if they have any other questions.
  - If user do not have any questions, call function end_call to hang up.`;

        // Trigger resize if necessary (assuming some auto-resize logic might exist)
        textarea.style.height = 'auto';
        textarea.style.height = textarea.scrollHeight + 'px';

        Toastify({
            text: "Example prompt loaded! You can now adjust it.",
            duration: 3000,
            close: true,
            gravity: "top",
            position: "right",
            style: { background: "#3b82f6", borderRadius: "10px" },
        }).showToast();
    }
}
