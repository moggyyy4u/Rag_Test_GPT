let isSending = false;
const conversationHistory = [];

function createAnswerSection(title) {
    const section = document.createElement("div");
    section.className = "answer-section";

    const heading = document.createElement("h3");
    heading.textContent = title;

    const body = document.createElement("div");
    body.className = "markdown-body";

    section.append(heading, body);
    return { section, body };
}

function appendInlineMarkdown(parent, text) {
    const tokenRegex = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*\n]+\*)/g;
    let lastIndex = 0;
    let match;

    while ((match = tokenRegex.exec(text)) !== null) {
        if (match.index > lastIndex) {
            parent.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
        }

        const token = match[0];
        let el;
        if (token.startsWith("`")) {
            el = document.createElement("code");
            el.textContent = token.slice(1, -1);
        } else if (token.startsWith("**")) {
            el = document.createElement("strong");
            el.textContent = token.slice(2, -2);
        } else {
            el = document.createElement("em");
            el.textContent = token.slice(1, -1);
        }
        parent.appendChild(el);
        lastIndex = tokenRegex.lastIndex;
    }

    if (lastIndex < text.length) {
        parent.appendChild(document.createTextNode(text.slice(lastIndex)));
    }
}

function renderTextBlocks(container, text) {
    const lines = text.split(/\r?\n/);
    let listEl = null;
    let listTag = null;

    function closeList() {
        if (listEl) {
            container.appendChild(listEl);
            listEl = null;
            listTag = null;
        }
    }

    for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed) {
            closeList();
            continue;
        }

        const ulMatch = trimmed.match(/^[-*]\s+(.*)$/);
        const olMatch = trimmed.match(/^\d+\.\s+(.*)$/);
        const headingMatch = trimmed.match(/^#{1,4}\s+(.*)$/);

        if (ulMatch) {
            if (listTag !== "ul") {
                closeList();
                listTag = "ul";
                listEl = document.createElement("ul");
            }
            const li = document.createElement("li");
            appendInlineMarkdown(li, ulMatch[1]);
            listEl.appendChild(li);
        } else if (olMatch) {
            if (listTag !== "ol") {
                closeList();
                listTag = "ol";
                listEl = document.createElement("ol");
            }
            const li = document.createElement("li");
            appendInlineMarkdown(li, olMatch[1]);
            listEl.appendChild(li);
        } else if (headingMatch) {
            closeList();
            const h4 = document.createElement("h4");
            appendInlineMarkdown(h4, headingMatch[1]);
            container.appendChild(h4);
        } else {
            closeList();
            const p = document.createElement("p");
            appendInlineMarkdown(p, trimmed);
            container.appendChild(p);
        }
    }

    closeList();
}

function renderMarkdown(container, rawText) {
    container.innerHTML = "";
    if (!rawText) return;

    const segments = rawText.split(/(```[\s\S]*?```)/g);
    for (const segment of segments) {
        if (!segment) continue;
        if (segment.startsWith("```") && segment.endsWith("```") && segment.length >= 6) {
            const inner = segment.slice(3, -3).replace(/^[a-zA-Z0-9_-]+\r?\n/, "");
            const pre = document.createElement("pre");
            const code = document.createElement("code");
            code.textContent = inner.trim();
            pre.appendChild(code);
            container.appendChild(pre);
        } else {
            renderTextBlocks(container, segment);
        }
    }
}

function scrollToLatest(element) {
    if (element && typeof element.scrollIntoView === "function") {
        element.scrollIntoView({ behavior: "auto", block: "end" });
    }
}

async function sendMessage() {
    if (isSending) return;

    const input = document.getElementById("messageInput");
    const sendBtn = document.getElementById("sendBtn");
    const filterSelect = document.getElementById("documentFilter");
    const message = input.value.trim();

    if (!message) return;

    const selectedFilename = filterSelect ? filterSelect.value : "";
    const historySnapshot = conversationHistory.slice(-6);

    isSending = true;
    if (sendBtn) {
        sendBtn.disabled = true;
        sendBtn.textContent = "Sending...";
    }
    input.value = "";

    const chatHistory = document.getElementById("chatHistory");

    const messageDiv = document.createElement("div");
    messageDiv.className = "chat-message";

    const userQuestion = document.createElement("div");
    userQuestion.className = "user-question";
    const userPara = document.createElement("p");
    userPara.textContent = selectedFilename
        ? `[${selectedFilename}] ${message}`
        : message;
    userQuestion.appendChild(userPara);

    const statusSection = document.createElement("div");
    statusSection.className = "answer-section";
    const statusPara = document.createElement("p");
    statusPara.textContent = "Thinking...";
    statusSection.appendChild(statusPara);

    messageDiv.append(userQuestion, statusSection);
    chatHistory.appendChild(messageDiv);
    scrollToLatest(messageDiv);

    let docUI = null;
    let genUI = null;
    let docRaw = "";
    let genRaw = "";

    function ensureDocSection() {
        if (!docUI) {
            docUI = createAnswerSection("From your uploaded notes");
            if (genUI) {
                messageDiv.insertBefore(docUI.section, genUI.section);
            } else {
                messageDiv.appendChild(docUI.section);
            }
        }
        return docUI;
    }

    function ensureGenSection() {
        if (!genUI) {
            genUI = createAnswerSection("General knowledge");
            messageDiv.appendChild(genUI.section);
        }
        return genUI;
    }

    try {
        const response = await fetch("/chat", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                message,
                filename: selectedFilename || null,
                history: historySnapshot
            })
        });

        if (!response.ok) {
            throw new Error("Server error: " + response.status);
        }

        const reader = response.body.getReader();
        const decoder = new TextDecoder();

        let buffer = "";
        let finalData = null;

        while (true) {
            const { value, done } = await reader.read();
            if (done) break;

            buffer += decoder.decode(value, { stream: true });
            const events = buffer.split("\n\n");
            buffer = events.pop();

            for (const event of events) {
                if (!event.startsWith("data: ")) continue;

                const data = JSON.parse(event.slice(6));

                if (data.type === "token") {
                    if (statusSection.parentNode) {
                        statusSection.remove();
                    }
                    if (data.section === "document") {
                        docRaw += data.content;
                        renderMarkdown(ensureDocSection().body, docRaw);
                    } else {
                        genRaw += data.content;
                        renderMarkdown(ensureGenSection().body, genRaw);
                    }
                    scrollToLatest(messageDiv);
                } else if (data.type === "complete") {
                    finalData = data;
                }
            }
        }

        if (statusSection.parentNode) {
            statusSection.remove();
        }

        if (!finalData) {
            throw new Error("Stream ended before completion event.");
        }

        if (finalData.document_answer) {
            renderMarkdown(ensureDocSection().body, finalData.document_answer);
        } else if (docUI) {
            docUI.section.remove();
            docUI = null;
        }

        if (finalData.general_answer) {
            renderMarkdown(ensureGenSection().body, finalData.general_answer);
        } else if (genUI) {
            genUI.section.remove();
            genUI = null;
        }

        const assistantSummary = [
            finalData.document_answer ? `Notes: ${finalData.document_answer}` : "",
            finalData.general_answer ? `General: ${finalData.general_answer}` : ""
        ].filter(Boolean).join("\n\n");

        if (assistantSummary) {
            conversationHistory.push({ role: "user", content: message });
            conversationHistory.push({ role: "assistant", content: assistantSummary });
        }

        if (finalData.sources && finalData.sources.length > 0) {
            const sourcesSection = document.createElement("div");
            sourcesSection.className = "sources-section";

            const sourcesHeading = document.createElement("h3");
            sourcesHeading.textContent = "Sources";

            const sourceList = document.createElement("div");
            sourceList.className = "source-list";

            sourcesSection.append(sourcesHeading, sourceList);

            const seenSources = new Set();
            let sourceNumber = 1;

            finalData.sources.forEach(source => {
                const sourceKey = `${source.filename}-${source.page}`;
                if (seenSources.has(sourceKey)) return;

                seenSources.add(sourceKey);

                const sourceCard = document.createElement("div");
                sourceCard.className = "source-card";

                const header = document.createElement("div");
                header.className = "source-card-header";

                const label = document.createElement("strong");
                label.textContent = `${sourceNumber}. ${source.filename}`;

                const pageBadge = document.createElement("span");
                pageBadge.textContent = `Page ${source.page}`;

                const metaRight = document.createElement("div");
                metaRight.className = "source-card-actions";
                metaRight.append(pageBadge);

                header.append(label, metaRight);
                sourceCard.appendChild(header);

                if (source.text) {
                    const toggleBtn = document.createElement("button");
                    toggleBtn.type = "button";
                    toggleBtn.className = "excerpt-toggle-btn";
                    toggleBtn.textContent = "Show excerpt";

                    const excerptPre = document.createElement("pre");
                    excerptPre.className = "source-excerpt";
                    excerptPre.textContent = source.text;
                    excerptPre.style.display = "none";

                    toggleBtn.addEventListener("click", () => {
                        const isHidden = excerptPre.style.display === "none";
                        excerptPre.style.display = isHidden ? "block" : "none";
                        toggleBtn.textContent = isHidden ? "Hide excerpt" : "Show excerpt";
                    });

                    metaRight.appendChild(toggleBtn);
                    sourceCard.appendChild(excerptPre);
                }

                sourceList.appendChild(sourceCard);
                sourceNumber++;
            });

            messageDiv.appendChild(sourcesSection);
        }

        scrollToLatest(messageDiv);
    } catch (error) {
        if (statusSection.parentNode) {
            statusSection.remove();
        }
        const errorDiv = document.createElement("div");
        errorDiv.className = "answer-section";
        errorDiv.textContent =
            "Something went wrong. Please check that Flask and Ollama are running.";

        messageDiv.appendChild(errorDiv);
        console.error(error);
    } finally {
        isSending = false;
        if (sendBtn) {
            sendBtn.disabled = false;
            sendBtn.textContent = "Send";
        }
    }
}


async function uploadFile() {
    const input = document.getElementById("fileInput");
    const file = input.files[0];

    if (!file) {
        document.getElementById("uploadResponse").textContent = "Please select a PDF first.";
        return;
    }

    const formData = new FormData();
    formData.append("file", file);

    const progressContainer = document.getElementById("uploadProgress");
    const progressBar = document.getElementById("progressBar");
    const progressText = document.getElementById("progressText");
    const uploadStatus = document.getElementById("uploadStatus");
    const uploadResponse = document.getElementById("uploadResponse");

    progressContainer.style.display = "block";
    progressBar.value = 0;
    progressText.textContent = "0%";
    uploadStatus.textContent = "Uploading PDF...";
    uploadResponse.textContent = "";

    const xhr = new XMLHttpRequest();
    let progressInterval = null;

    xhr.open("POST", "/upload");

    xhr.upload.addEventListener("progress", function(event) {
        if (event.lengthComputable) {
            const percent = Math.round((event.loaded / event.total) * 20);

            progressBar.value = percent;
            progressText.textContent = percent + "%";

            if (percent === 20 && !progressInterval) {
                uploadStatus.textContent = "Processing PDF...";

                progressInterval = setInterval(async function() {
                    try {
                        const response = await fetch("/upload-progress");
                        const progress = await response.json();

                        progressBar.value = progress.percent;
                        progressText.textContent = progress.percent + "%";
                        uploadStatus.textContent = progress.status;
                    } catch (error) {
                        console.log("Progress update failed:", error);
                    }
                }, 500);
            }
        }
    });

    xhr.onload = function() {
        if (progressInterval) {
            clearInterval(progressInterval);
        }

        let data;

        try {
            data = JSON.parse(xhr.responseText);
        } catch (error) {
            uploadStatus.textContent = "Upload failed.";
            uploadResponse.textContent = "Invalid server response.";
            return;
        }

        if (xhr.status >= 200 && xhr.status < 300) {
            progressBar.value = 100;
            progressText.textContent = "100%";
            uploadStatus.textContent = "Upload and processing complete!";
            uploadResponse.textContent = `Uploaded: ${data.filename}`;
            loadDocuments();
        } else {
            uploadStatus.textContent = "Upload failed.";
            uploadResponse.textContent = data.message || "Something went wrong.";
        }
    };

    xhr.onerror = function() {
        if (progressInterval) {
            clearInterval(progressInterval);
        }

        uploadStatus.textContent = "Upload failed.";
        uploadResponse.textContent = "Network error. Please try again.";
    };

    xhr.send(formData);
}

async function loadDocuments() {
    const listEl = document.getElementById("documentList");
    const filterSelect = document.getElementById("documentFilter");
    if (!listEl) return;

    try {
        const response = await fetch("/documents");
        if (!response.ok) {
            throw new Error("Failed to load documents");
        }
        const data = await response.json();
        const docs = data.documents || [];

        if (filterSelect) {
            const previousValue = filterSelect.value;
            filterSelect.innerHTML = "";
            const allOption = document.createElement("option");
            allOption.value = "";
            allOption.textContent = "All uploaded documents";
            filterSelect.appendChild(allOption);

            docs.forEach(doc => {
                const opt = document.createElement("option");
                opt.value = doc.filename;
                opt.textContent = doc.filename;
                filterSelect.appendChild(opt);
            });

            if (docs.some(d => d.filename === previousValue)) {
                filterSelect.value = previousValue;
            }
        }

        listEl.innerHTML = "";
        if (docs.length === 0) {
            const emptyMsg = document.createElement("p");
            emptyMsg.className = "empty-docs";
            emptyMsg.textContent = "No documents indexed yet.";
            listEl.appendChild(emptyMsg);
            return;
        }

        docs.forEach(doc => {
            const item = document.createElement("div");
            item.className = "document-item";

            const info = document.createElement("div");
            info.className = "document-meta";

            const name = document.createElement("strong");
            name.textContent = doc.filename;

            const count = document.createElement("span");
            count.textContent = `${doc.chunks} chunk${doc.chunks === 1 ? "" : "s"}`;

            info.append(name, count);

            const deleteBtn = document.createElement("button");
            deleteBtn.type = "button";
            deleteBtn.className = "delete-btn";
            deleteBtn.textContent = "Delete";
            deleteBtn.addEventListener("click", () => deleteDocument(doc.filename, deleteBtn));

            item.append(info, deleteBtn);
            listEl.appendChild(item);
        });
    } catch (error) {
        console.error("Error loading documents:", error);
    }
}

async function deleteDocument(filename, button) {
    if (!window.confirm(`Delete "${filename}" and remove it from the search index?`)) {
        return;
    }

    const uploadResponse = document.getElementById("uploadResponse");
    if (button) {
        button.disabled = true;
        button.textContent = "Deleting...";
    }

    try {
        const response = await fetch(`/documents/${encodeURIComponent(filename)}`, {
            method: "DELETE"
        });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.message || "Failed to delete document");
        }
        uploadResponse.textContent = data.message || `Deleted ${filename}`;
        await loadDocuments();
    } catch (error) {
        if (button) {
            button.disabled = false;
            button.textContent = "Delete";
        }
        uploadResponse.textContent = error.message || "Failed to delete document.";
        console.error("Error deleting document:", error);
    }
}

document.getElementById("messageInput").addEventListener("keydown", function(event) {
    if (event.key === "Enter" && !isSending) {
        sendMessage();
    }
});

loadDocuments();
