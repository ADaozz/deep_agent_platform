package com.example.oa.workflow;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.http.*;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestTemplate;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HashMap;
import java.util.Map;

/**
 * Minimal Java 8 / Spring Boot 2 integration client for Deep Agent Platform Versioned Workflow API.
 * Demonstrates:
 *  1) Idempotent fixed-version workflow invocation (POST /invoke?mode=async)
 *  2) Gap-free incremental cursor polling + HTTP 410 consistent reconcile recovery
 *  3) Pull-Ack per-resource reconciliation loop (for intranet firewalls / IAM / ERP)
 *  4) HMAC-SHA256 Webhook verification (for optional Outbox Push mode)
 */
public class WorkflowPlatformClient {
    private final RestTemplate restTemplate;
    private final ObjectMapper mapper = new ObjectMapper();
    private final String baseUrl;      // e.g. http://platform.internal:28000
    private final String workflowId;   // e.g. wf_xxx
    private final String versionRef;   // e.g. v2-a1b2c3d4
    private final String apiKey;       // X-Workflow-Api-Key (deployment-scoped)

    public WorkflowPlatformClient(RestTemplate restTemplate, String baseUrl,
                                  String workflowId, String versionRef, String apiKey) {
        this.restTemplate = restTemplate;
        this.baseUrl = baseUrl.replaceAll("/+$", "");
        this.workflowId = workflowId;
        this.versionRef = versionRef;
        this.apiKey = apiKey;
    }

    private String versionBase() {
        return baseUrl + "/api/v1/workflows/" + workflowId + "/versions/" + versionRef;
    }

    private HttpHeaders authHeaders(String idempotencyKey, String businessKey) {
        HttpHeaders h = new HttpHeaders();
        h.setContentType(MediaType.APPLICATION_JSON);
        h.set("X-Workflow-Api-Key", apiKey);
        if (idempotencyKey != null && !idempotencyKey.isEmpty()) {
            h.set("Idempotency-Key", idempotencyKey);
        }
        if (businessKey != null && !businessKey.isEmpty()) {
            h.set("X-Business-Key", businessKey);
        }
        return h;
    }

    /** 1. Start a workflow reliably with Idempotency-Key & X-Business-Key. */
    public JsonNode invokeAsync(String businessKey, String idempotencyKey, Map<String, Object> inputs) throws Exception {
        HttpEntity<Map<String, Object>> req = new HttpEntity<>(inputs, authHeaders(idempotencyKey, businessKey));
        ResponseEntity<String> resp = restTemplate.exchange(
                versionBase() + "/invoke?mode=async", HttpMethod.POST, req, String.class);
        return mapper.readTree(resp.getBody());
    }

    /** 2. Poll incremental events; handles HTTP 410 expired cursor via consistent /reconcile snapshot. */
    public JsonNode pollEventsOrReconcile(String cursor) throws Exception {
        String url = versionBase() + "/events?limit=100" + (cursor != null ? "&cursor=" + cursor : "");
        try {
            ResponseEntity<String> resp = restTemplate.exchange(
                    url, HttpMethod.GET, new HttpEntity<>(authHeaders(null, null)), String.class);
            return mapper.readTree(resp.getBody());
        } catch (HttpClientErrorException ex) {
            if (ex.getRawStatusCode() == 410) {
                ResponseEntity<String> snap = restTemplate.exchange(
                        versionBase() + "/reconcile?limit=100&offset=0",
                        HttpMethod.GET, new HttpEntity<>(authHeaders(null, null)), String.class);
                return mapper.readTree(snap.getBody());
            }
            throw ex;
        }
    }

    /** 3a. Pull pending per-resource desired-state deltas (e.g. intranet firewall IP ban/unban). */
    public JsonNode pullPendingResourceReconciles(String resourceType) throws Exception {
        String url = versionBase() + "/resource-reconcile/pending?limit=100"
                + (resourceType != null ? "&resource_type=" + resourceType : "");
        ResponseEntity<String> resp = restTemplate.exchange(
                url, HttpMethod.GET, new HttpEntity<>(authHeaders(null, null)), String.class);
        return mapper.readTree(resp.getBody());
    }

    /** 3b. Acknowledge per-resource convergence result (generation-fenced). */
    public JsonNode ackResourceReconcile(String stateId, long targetGeneration, boolean succeeded,
                                         Map<String, Object> observedState, String errorMessage) throws Exception {
        Map<String, Object> body = new HashMap<>();
        body.put("target_generation", targetGeneration);
        body.put("succeeded", succeeded);
        if (observedState != null) body.put("observed_state", observedState);
        if (errorMessage != null) body.put("error_message", errorMessage);
        ResponseEntity<String> resp = restTemplate.exchange(
                versionBase() + "/resource-reconcile/" + stateId + "/ack",
                HttpMethod.POST, new HttpEntity<>(body, authHeaders(null, null)), String.class);
        return mapper.readTree(resp.getBody());
    }

    /** 4. Verify optional Outbox Webhook HMAC-SHA256 signature on raw UTF-8 body bytes. */
    public static boolean verifyWebhookSignature(String timestampMs, String signatureHex,
                                                 byte[] rawBody, String secret) throws Exception {
        long skew = Math.abs(System.currentTimeMillis() - Long.parseLong(timestampMs));
        if (skew > 5 * 60_000L) return false;
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
        mac.update((timestampMs + "\n").getBytes(StandardCharsets.UTF_8));
        byte[] digest = mac.doFinal(rawBody);
        StringBuilder sb = new StringBuilder(digest.length * 2);
        for (byte b : digest) sb.append(String.format("%02x", b));
        return MessageDigest.isEqual(
                sb.toString().getBytes(StandardCharsets.UTF_8),
                signatureHex.getBytes(StandardCharsets.UTF_8));
    }
}
