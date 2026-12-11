ui = true

api_addr     = "http://127.0.0.1:28200"
cluster_addr = "http://127.0.0.1:28201"

storage "raft" {
  path    = "/home/neo/project/deep_agent_platform/.platform/data/openbao"
  node_id = "dap-openbao-1"
}

listener "tcp" {
  address     = "127.0.0.1:28200"
  tls_disable = 1
}
