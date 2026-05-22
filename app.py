import streamlit as st
import os
import warnings

# --- Suppress Noisy Library Warnings ---
os.environ["TRANSFORMERS_VERBOSITY"] = "error"
warnings.filterwarnings("ignore")

from dotenv import load_dotenv

# LangChain Imports
from langchain_core.tools import Tool, StructuredTool
from langchain_community.utilities import SQLDatabase
from langchain_community.agent_toolkits import SQLDatabaseToolkit
from langchain_community.agent_toolkits import create_sql_agent
from langchain_openai import ChatOpenAI, OpenAIEmbeddings
from langchain_core.tools import Tool 

# Modern Agent Import (Now that you have the latest LangChain!)
from langchain.agents import create_tool_calling_agent, AgentExecutor 
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

# RAG Imports
from langchain_community.document_loaders import PyPDFLoader
from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain_community.vectorstores import FAISS
from langchain.tools.retriever import create_retriever_tool

# --- 1. Page Configuration & UI ---
st.set_page_config(page_title="Dynamic Multi-Agent System", page_icon="🤖", layout="wide")
st.title("🤖 Dynamic Multi-Agent System")
st.write("Master Router -> SQL | RAG | Reasoning (Powered by OpenAI)")

load_dotenv()

# --- 2. Sidebar: Dynamic File Upload for RAG ---
with st.sidebar:
    st.header("📄 Knowledge Base (RAG)")
    st.write("Upload a PDF to activate the PDF Search Agent.")
    uploaded_file = st.file_uploader("Upload PDF", type=["pdf"])
    
    pdf_path = None
    if uploaded_file is not None:
        pdf_path = "temp_uploaded.pdf"
        with open(pdf_path, "wb") as f:
            f.write(uploaded_file.getbuffer())
        st.success(f"Active Document: {uploaded_file.name}")
    else:
        st.info("PDF Search Agent is currently inactive. Upload a file to enable.")

# --- 3. Initialize the OpenAI LLM ---
@st.cache_resource
def get_llm():
    return ChatOpenAI(
        model="gpt-4o",                    
        temperature=0
    )

llm = get_llm()

# --- 4. Build Sub-Agent 1: SQL Database Agent ---
@st.cache_resource
def create_sql_tool():
    db_uri = f"postgresql+psycopg2://{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}@{os.getenv('DB_HOST')}:{os.getenv('DB_PORT')}/{os.getenv('DB_NAME')}"
    db = SQLDatabase.from_uri(db_uri)
    
    try:
        with open("sql_prompt.md", "r", encoding="utf-8") as file:
            custom_instructions = file.read()
    except FileNotFoundError:
        st.error("sql_prompt.md not found! Proceeding with default SQL rules.")
        custom_instructions = "You are a PostgreSQL expert."

    toolkit = SQLDatabaseToolkit(db=db, llm=llm)
    
    sql_agent = create_sql_agent(
        llm=llm,
        toolkit=toolkit,
        verbose=True, 
        prefix=custom_instructions,
        agent_type="openai-tools"
    )
    
    # We create a wrapper function to perfectly format the input for the SQL agent
    def sql_func(query: str) -> str:
        response = sql_agent.invoke({"input": query})
        return response["output"]
    
    return StructuredTool.from_function(
        name="SQL_Database_Agent",
        func=sql_func,
        description="ALWAYS use this tool if the user asks about hardware, inventory, databases, records, or SQL tables."
    )

# --- 5. Build Sub-Agent 2: RAG (PDF) Agent ---
@st.cache_resource
def create_pdf_tool(current_pdf_path: str):
    if not current_pdf_path:
        return None
        
    try:
        loader = PyPDFLoader(current_pdf_path)
        documents = loader.load()
        
        text_splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200)
        splits = text_splitter.split_documents(documents)
        
        embeddings = OpenAIEmbeddings() 
        vectorstore = FAISS.from_documents(splits, embeddings)
        retriever = vectorstore.as_retriever()
        
        return create_retriever_tool(
            retriever,
            name="PDF_Search_Agent",
            description="Use this tool to search for information inside company documents, policies, or PDFs. For any text-heavy document questions, use this!"
        )
    except Exception as e:
        st.error(f"Error processing PDF: {e}")
        return None

# --- 6. Build Sub-Agent 3: General Reasoning Agent ---
def create_reasoning_tool():
    reasoning_prompt = ChatPromptTemplate.from_messages([
        ("system", "You are the General Reasoning Agent. You handle logic, coding, and general knowledge. Answer directly."),
        ("user", "{input}")
    ])
    
    reasoning_chain = reasoning_prompt | llm
    
    def reasoning_func(query: str) -> str:
        response = reasoning_chain.invoke({"input": query})
        return response.content
        
    return StructuredTool.from_function(
        name="General_Reasoning_Agent",
        func=reasoning_func,
        description="Use this tool for general knowledge, math, logic puzzles, coding, or casual greetings like 'hi'."
    )

# --- 7. Assemble the Master Router ---
@st.cache_resource
def initialize_master_agent(active_pdf_path):
    sql_tool = create_sql_tool()
    reasoning_tool = create_reasoning_tool()
    
    master_tools = [sql_tool, reasoning_tool]
    
    if active_pdf_path:
        rag_tool = create_pdf_tool(active_pdf_path)
        if rag_tool:
            master_tools.append(rag_tool)
    
    try:
        master_prompt_text = open("master_prompt.md", "r", encoding="utf-8").read()
    except FileNotFoundError:
        master_prompt_text = "You are a Master Router. Route to the correct tool."

    master_prompt_template = ChatPromptTemplate.from_messages([
        ("system", master_prompt_text),
        ("user", "{input}"),
        MessagesPlaceholder(variable_name="agent_scratchpad"),
    ])
    
    master_agent = create_tool_calling_agent(llm, master_tools, master_prompt_template)
    
    return AgentExecutor(agent=master_agent, tools=master_tools, verbose=True, return_intermediate_steps=True)

master_executor = initialize_master_agent(pdf_path)

# --- 8. Manage UI Chat History ---
if "messages" not in st.session_state:
    st.session_state.messages = []

for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        st.markdown(message["content"])

# --- 9. Chat Input & Execution ---
if prompt := st.chat_input("Ask about databases, upload a PDF, or chat..."):
    
    st.chat_message("user").markdown(prompt)
    st.session_state.messages.append({"role": "user", "content": prompt})

    with st.chat_message("assistant"):
        with st.spinner("Routing your request..."):
            try:
                response = master_executor.invoke({"input": prompt})
                final_answer = response["output"]
                
                # PROGRAMMATIC TRANSPARENCY FIX:
                if "intermediate_steps" in response and len(response["intermediate_steps"]) > 0:
                    action = response["intermediate_steps"][0][0]
                    tool_used = action.tool
                    final_answer = f"**🤖 [Agent Used: {tool_used}]**\n\n" + final_answer
                else:
                    final_answer = "**🤖 [Direct Response]**\n\n" + final_answer
                
                st.markdown(final_answer)
                st.session_state.messages.append({"role": "assistant", "content": final_answer})
                
            except Exception as e:
                error_msg = f"An error occurred: {e}"
                st.error(error_msg)
                st.session_state.messages.append({"role": "assistant", "content": error_msg})