import os
import uuid
from pathlib import Path
from typing import List, Optional
import pypdf
import markdown
from docx import Document
from bs4 import BeautifulSoup  #解析HTML，把md转出的标签去掉
import re  #正则表达式：处理空白行等文本清洗

from ..core.config import settings

class DocumentParser:
    @staticmethod
    async def save_upload_file(upload_file, user_id: str = "default") -> str:
        """
        保存上传的文件到本地，返回文件路径
        """
        #生成唯一文件名，防止重名覆盖
        ext = Path(upload_file.filename).suffix   #suffix:后缀(如.pdf)
        # upload_file.filename:获取原始文件名
        safe_filename = f"{uuid.uuid4()}{ext}"

        #按用户分目录存放（为以后多租户做准备）
        user_dir = Path(settings.upload_dir) / user_id
        #使用/ ：获取拼接路径，得到用户专属子目录（例如./uploads/default）
        user_dir.mkdir(parents=True, exist_ok=True)
        """
        使用pathlib.path.mkdir()方法创建目录：
        parents=True:如果父目录不存在，自动递归创建
        exist_ok=True:如果目录已存在，不抛出FileExistsError,静默跳过 
        """

        file_path = user_dir / safe_filename
        content = await upload_file.read()

        with open(file_path, "wb") as f:
            #以二进制写模式打开，with保证用完自动关闭
            f.write(content)

        return str(file_path)

    @staticmethod
    async def extract_text_from_pdf(file_path: str) -> List[tuple[int, str]]:
        """从PDF提取文本"""
        pages = []
        try:
            with open(file_path, "rb") as f:
                #以二进制读模式打开，with保证自动关闭
                reader = pypdf.PdfReader(f)
                for page_no, page in enumerate(reader.pages, 1):
                    #从0开始累加页码和每页的内容，内置函数，用于生成数据（页码和每一页的内容）
                    page_text = page.extract_text()
                    if page_text:
                        #按(页码, 文本)存进列表，方便后续按页分块
                        pages.append((page_no, page_text.strip()))
                        #将每一次生成的结果累加到pages里面
        except Exception as e:
            raise ValueError(f"PDF 解析失败：{str(e)}")

        return pages  #[(页码, 纯文本)]列表

    @staticmethod
    async def extract_text_form_markdown(file_path: str) -> str:
        """从markdown 提取文本（去除标记符号）"""
        with open(file_path, "r", encoding="utf-8") as f:
            md_content = f.read()
        #转化成HTML，再提取纯文本,例如(# 你好)-> (<h1>你好</h1>)
        html = markdown.markdown(md_content)
        soup = BeautifulSoup(html, "html.parser")
        #用BeautifulSoup把HTML解析成树形结构，方便提取纯文本

        #关键：h1-h6还原成"#文本行"，否则get_text会把#剥掉，分块器的"\n"分隔符就永远匹配不到，md就不能按标题切
        for tag in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
            tag.replace_with(f"{'#' * int(tag.name[1])} {tag.get_text()}")
        text = soup.get_text()
        #get_text()方法会将HTML里所有标签去掉，只留下纯文字内容
        #清理多余行
        text = re.sub(r'\n\s*\n', '\n\n', text)
        #多个空行压缩成一个，避免分块时切出空块
        return text.strip()

    @staticmethod
    async def extract_text_from_txt(file_path: str) -> str:
        """提取TXT文本"""
        with open(file_path, "r", encoding="utf-8") as f:
            return f.read().strip()

    @staticmethod
    async def extract_text_from_docx(file_path: str) -> str:
        """从Word（.docx）文件中提取纯文本"""
        try:
            doc = Document(file_path)
            full_text = []
            for para in doc.paragraphs:
                if para.text.strip():
                    full_text.append(para.text)
            return "\n".join(full_text)
        except Exception as e:
            raise ValueError(f"DOCX 解析失败:{str(e)}")

    @staticmethod
    async def parse_document(file_path: str) -> List[tuple[int, str]]:
        """根据文件扩展名自动选择解析器"""
        ext = Path(file_path).suffix.lower()
        if ext == ".pdf":
            return await DocumentParser.extract_text_from_pdf(file_path)
        elif ext == ".md":
            return [(None, await DocumentParser.extract_text_form_markdown(file_path))]
        elif ext == ".txt":
            return [(None, await DocumentParser.extract_text_from_txt(file_path))]
        elif ext == ".docx":
            return [(None, await DocumentParser.extract_text_from_docx(file_path))]
        else:
            raise ValueError(f"不支持的文件格式：{ext}")