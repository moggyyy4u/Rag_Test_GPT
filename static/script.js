function createAnswerSection(title) {
    const section = document.createElement("div");
    section.className = "answer-section";

    const heading = document.createElement("h3");
    heading.textContent = title;

    const paragraph = document.createElement("p");
    paragraph.style.whiteSpace = "pre-wrap";

    section.append(heading, paragraph);
    return { section, paragraph };
}

async function sendMessage() {
    const input = document.getElementById("messageInput");
    const message = input.value.trim();

    if (!message) return;

    input.value = "";

    const chatHistory = document.getElementById("chatHistory");

    const messageDiv = document.createElement("div");
    messageDiv.className = "chat-message";

    const userQuestion = document.createElement("div");
    userQuestion.className = "user-question";
    const userPara = document.createElement("p");
    userPara.textContent = message;
    userQuestion.appendChild(userPara);

    const statusSection = document.createElement("div");
    statusSection.className = "answer-section";
    const statusPara = document.createElement("p");
    statusPara.textContent = "Thinking...";
    statusSection.appendChild(statusPara);

    messageDiv.append(userQuestion, statusSection);
    chatHistory.appendChild(messageDiv);

    let docUI = null;
    let genUI = null;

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
            body: JSON.stringify({ message })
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
                        ensureDocSection().paragraph.textContent += data.content;
                    } else {
                        ensureGenSection().paragraph.textContent += data.content;
                    }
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
            ensureDocSection().paragraph.textContent = finalData.document_answer;
        } else if (docUI) {
            docUI.section.remove();
            docUI = null;
        }

        if (finalData.general_answer) {
            ensureGenSection().paragraph.textContent = finalData.general_answer;
        } else if (genUI) {
            genUI.section.remove();
            genUI = null;
        }

        if (finalData.sources && finalData.sources.length > 0) {
            const sourcesSection = document.createElement("div");
            sourcesSection.className = "sources-section";

            sourcesSection.innerHTML = `
                <h3>Sources</h3>
                <div class="source-list"></div>
            `;

            const sourceList = sourcesSection.querySelector(".source-list");
            const seenSources = new Set();
            let sourceNumber = 1;

            finalData.sources.forEach(source => {
                const sourceKey = `${source.filename}-${source.page}`;
                if (seenSources.has(sourceKey)) return;

                seenSources.add(sourceKey);

                const sourceCard = document.createElement("div");
                sourceCard.className = "source-card";
                sourceCard.textContent =
                    `${sourceNumber}. ${source.filename} — Page ${source.page}`;

                sourceList.appendChild(sourceCard);
                sourceNumber++;
            });

            messageDiv.appendChild(sourcesSection);
        }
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
    if (!listEl) return;

    try {
        const response = await fetch("/documents");
        if (!response.ok) {
            throw new Error("Failed to load documents");
        }
        const data = await response.json();
        const docs = data.documents || [];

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

document.getElementById("messageInput").addEventListener("keydown",function(event){
    if (event.key === "Enter"){
        sendMessage();
    }
});

loadDocuments();